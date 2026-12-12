"""The checks an approved Kernel candidate passes before it is switched in (protected Kernel, ADR-0023).

`checks` makes two throwaway directories and runs there: the round trip between the old and the new Kernel (the
candidate does one full Run on the way), the existing tests on the old Kernel and on the candidate, compared with
each other (outside the sandbox: they start instances), and the candidate's new tests inside the outer box.
A process a check leaves behind fails the candidate.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from kernel import filelock, kernel_box, kernel_gate, kernel_line, survivors
from kernel.records import brief


SUITE = ("bin", "test")


read_note = filelock.read_note


LOG_TAIL_BYTES = 64_000


def _read(path: Path) -> str:
    """读 Kernel 自己开的文件（日志、等批准的记录）的末尾一段。日志的内容是检查命令打出来的，可能非常大。
    实例写的文件用 read_note。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - LOG_TAIL_BYTES))
            return f.read(LOG_TAIL_BYTES).decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


# ====================================================================== 批准之后、换上之前的检查（在沙箱外运行候选的代码）

AFTER_APPROVAL = ("old_tests", "new_tests", "canary", "roundtrip")


def result_rows(root: Path, name: str) -> list[dict] | None:
    """读检查命令写下的结果（bin/test --json）。写它的是候选的代码，所以当敌意数据读：不跟链接、只认普通文件、
    限大小（filelock.read_note），每一项的 id 和 status 都得是不长的字符串。有一处不对就整份不认。"""
    try:
        data = json.loads(read_note(root, name))
    except (ValueError, RecursionError, MemoryError):  # 嵌套极深、极大的内容：按“读不了”算，不让进程死在这里
        return None
    ok = isinstance(data, list) and all(
        isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("status"), str)
        and 0 < len(r["id"]) <= 300 and len(r["status"]) <= 40 for r in data)
    return [r for r in data if not r.get("fixture")] if ok else None


def _broken_by_candidate(base_rows: list[dict] | None, rows: list[dict]) -> tuple[list[str], list[str]]:
    """候选那一遍没过的项分两堆：（候选弄坏的，这个环境里旧 Kernel 也过不了的）。没有基准时全算候选的。"""
    old_bad = {r["id"] for r in base_rows or [] if r["status"] not in ("ok", "skip")}
    bad = sorted(r["id"] for r in rows if r["status"] not in ("ok", "skip"))
    return [i for i in bad if i not in old_bad], [i for i in bad if i in old_bad]


def _against_baseline(base_rows: list[dict] | None, rows: list[dict]) -> str:
    """候选那一遍和基准（旧测试跑旧 Kernel）比：跑的项要一样，跳过的项要一样。一样返回空串，否则是原因。
    过没过不在这里看：那是 _broken_by_candidate 的事。"""
    if not base_rows:
        return "基准没跑出来（现有的检查跑旧 Kernel 没有留下结果），没法比跑了哪些、跳过了哪些"

    def some(ids) -> str:
        ids = sorted(ids)
        return "、".join(ids[:5]) + (f" 等 {len(ids)} 项" if len(ids) > 5 else "")
    old, new = {r["id"] for r in base_rows}, {r["id"] for r in rows}
    old_skip = {r["id"] for r in base_rows if r["status"] == "skip"}
    new_skip = {r["id"] for r in rows if r["status"] == "skip"}
    if old - new:
        return f"旧 Kernel 上跑的这些项，候选上没有跑：{some(old - new)}"
    if new - old:
        return f"候选上多跑出了旧 Kernel 上没有的项：{some(new - old)}（现有的检查一个字没改，不该多出来）"
    if new_skip - old_skip:
        return f"这些项在旧 Kernel 上是跑了的，在候选上被跳过了：{some(new_skip - old_skip)}"
    if old_skip - new_skip:
        return f"这些项在旧 Kernel 上是跳过的，在候选上却跑了：{some(old_skip - new_skip)}（和基准不一样，请人看）"
    return ""


def _newly_skipped(base_rows: list[dict] | None, rows: list[dict]) -> list[str]:
    """候选上被跳过、旧 Kernel 上没有跳过（或根本没有）的项。"""
    old = {r["id"] for r in base_rows or [] if r["status"] == "skip"}
    return sorted(r["id"] for r in rows if r["status"] == "skip" and r["id"] not in old)


LATE = "late"                           # bin/test --start-within：到时候了还没轮到的项
BOXED = ("new_tests",)                  # 在外层沙箱里跑的
UNBOXED = ("roundtrip", "old_tests")    # 要起实例（内层沙箱），所以只能在沙箱外跑；环境是从零写的，主目录是一次性的


def checks(k, a: dict, base: Path, cand: Path, st: kernel_gate.Settings, time_left) -> tuple[str, str, dict]:
    """返回（结局, 没过的原因, {"evidence":…, "counts":…}）。结局：finished / stopped / time_limit。

    两个一次性目录，每次都新建、名字带随机串、绝不复用（上一次留下的进程就算还活着，也碰不到这一次的）：
    - out：旧 Kernel、候选、去掉新测试的候选，在沙箱外跑的两项检查用；
    - box：只有候选的一份拷贝，新加的测试在外层沙箱里用，沙箱只许写这一个目录。
    用完不管过没过都删掉。"""
    work = Path(a["workspace"]).parent
    for stale in [*work.glob(f"{a['id']}-kcheck*"), *work.glob(f"{a['id']}-kbox*")]:
        kernel_box.remove(stale)  # 上一次没收尾留下的
    out = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kcheck-", dir=work))
    box = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kbox-", dir=work))
    try:
        left_behind: list[str] = []
        return _left_verdict(_checks_in(k, a, base, cand, st, time_left, out, box, left_behind), left_behind)
    finally:
        kernel_box.remove(out)
        kernel_box.remove(box)


def _left_verdict(result: tuple[str, str, dict], left_behind: list[str]) -> tuple[str, str, dict]:
    """检查命令清理之后还有带记号的进程活着：不管别的结果怎样（过了、没过、被叫停、到了时长上限），
    这次都按没过算，候选不换上，要重新提交。这句话放在原因的最前面。"""
    if not left_behind:
        return result
    return "finished", ("有进程没清干净：检查命令放出来的进程，清理之后还活着（" + "、".join(left_behind)
                        + "）。这个候选不换上，要重新提交；留下的进程请人查一下（`ps -axEww | grep SIA_KCHECK`）。"
                        + (f"另外：{result[1]}" if result[1] else "")), {}


def _checks_in(k, a: dict, base: Path, cand: Path, st: kernel_gate.Settings, time_left, ws: Path, box: Path,
               left_behind: list[str]) -> tuple[str, str, dict]:
    import sys
    old_files, new_files = kernel_line.files(base), kernel_line.files(cand)
    added_tests = sorted(r for r in new_files if r not in old_files and r.startswith("tests/") and r.endswith(".py"))
    # tests/added/ 里的（这次新加的，和以前经 Kernel Line 加进来、已经装着的）永远只在外层沙箱里跑：
    # 那个目录不是包，沙箱外的那两遍（bin/test 平常的发现）不会导入它。
    boxed_tests = sorted(r for r in new_files if r.startswith("tests/added/") and r.endswith(".py"))
    picked = kernel_line.pick_tests(base, cand)
    suite = list(st.suite_names) or [name for name, _ in picked.suite]
    for name, src in (("old", base), ("new", cand), ("mix", cand)):
        kernel_box.copy(src, ws / name)
    for rel in boxed_tests:  # 现有的测试跑候选时，tests/added/ 里的不在场（它们只在沙箱里另跑）
        (ws / "mix" / rel).unlink()
    kernel_box.copy(cand, box / "new")
    env, env_in_box = kernel_box.check_env(ws), kernel_box.box_env(box)
    if quiet := os.environ.get(survivors.QUIET_PASSES_ENV):  # tests only; the box keeps its bare environment
        env[survivors.QUIET_PASSES_ENV] = quiet
    # 不少现有的检查要“正在跑的 Kernel 是一个 git 仓库”（kernels._store_running）；光是一份拷贝，它们在哪一份 Kernel 上都过不了
    for name in ("old", "mix"):
        for argv in (("init", "-q", "-b", "master"), ("add", "-A"),
                     ("-c", "user.name=sia-check", "-c", "user.email=sia-check@localhost", "-c", "commit.gpgsign=false",
                      "commit", "-q", "-m", "kernel-check")):
            subprocess.run(["/usr/bin/git", *argv], cwd=ws / name, env=env, capture_output=True, check=False)
    logs = Path(a.get("log_dir") or k.runs_dir / a["id"])
    logs.mkdir(parents=True, exist_ok=True)
    k.record.event("kernel_checks_started", a["id"], added_tests=added_tests, suite_names=list(st.suite_names),
                   suite=suite, boxed_names=[name for name, _ in picked.boxed], elsewhere=list(picked.elsewhere),
                   boxed=list(BOXED), unboxed=list(UNBOXED))

    def run(label: str, cwd: str, *argv: str, boxed: bool = False) -> tuple[str, str, int]:
        log = logs / f"{len(list(logs.glob('*.out'))) + 1:03d}-{label}.out"
        command = [sys.executable, *argv]
        if boxed:
            command = [kernel_box.SANDBOX_EXEC, "-p", kernel_box.box_profile(k, box), *command]
        kind, code, left = kernel_box.run(k, command, (box if boxed else ws) / cwd, log, float(st.checks_timeout_seconds),
                                time_left, env_in_box if boxed else env)
        if left:
            left_behind.append(f"{label}（{left} 个，{'在外层沙箱里' if boxed else '在沙箱外，没有任何东西关着它'}）")
            k.record.event("kernel_check_left_processes", a["id"], check=label, count=left, boxed=boxed)
        return kind, " ".join(_read(log).splitlines()[-6:]), code

    def ended(kind: str, what: str) -> tuple[str, str, dict] | None:
        if kind in ("stopped", "time_limit"):
            return kind, "", {}
        if kind == "timeout":
            return "finished", f"{what}跑了 {st.checks_timeout_seconds} 秒还没跑完，按没过处理", {}
        return None

    # 一、走过去再走回来：旧 Kernel、候选、再回旧 Kernel，各完整做一次 Run（假智能体、假 GitHub）。用旧 Kernel 的代码来查。
    kind, tail, code = run("kernel-roundtrip", "old", "-m", "kernel.roundtrip_check", "--old", str(ws / "old"),
                           "--new", str(ws / "new"))
    stop = ended(kind, "走过去再走回来")
    if stop:
        return stop
    if code != 0:
        return "finished", "走过去再走回来没过：" + brief(tail, 800), {}

    # 二、现有的测试跑候选：只跑和改动相关的（kernel_line.pick_tests），必须全部通过
    #     （并行时没过的组，bin/test 自己会单独再跑一遍）。
    if not (ws / "mix" / SUITE[0] / SUITE[1]).is_file():
        return "finished", "这份 Kernel 没有 bin/test，没法做“现有的检查跑新 Kernel”", {}
    within = () if st.suite_names else ("--start-within", str(st.tests_start_within_seconds))
    kind, tail, code = run("kernel-suite", "mix", "bin/test", "--json", str(ws / "mix.json"), *within, *suite)
    stop = ended(kind, "现有的检查跑候选")
    if stop:
        return stop
    rows = result_rows(ws, "mix.json")
    late = sorted(r["id"] for r in rows or [] if r["status"] == LATE)
    rows = [r for r in rows or [] if r["status"] != LATE]
    bad = sorted(r["id"] for r in rows if r["status"] not in ("ok", "skip"))
    if not rows or (code != 0 and not bad):
        return "finished", f"现有的检查跑候选没过：检查没有正常跑完：{brief(tail, 400)}", {}
    # 没过的、跳过的那几项，在同样的环境里拿旧 Kernel 跑一遍对照。两个用处——
    # 一、旧 Kernel 上没跳过的，候选上也不许跳过：不比的话，让一条检查在候选上跳过就等于关掉了它。
    # 二、这个环境里（一次性主目录、没有登录）旧 Kernel 自己也过不了的项不算候选的错（a-0353：全量里有 8 项要真实登录）。
    #     这些项单记一条事件、写进结局里——它们在这一步等于没查，要在有登录的地方另跑（ADR-0023）。
    unsure, old_rows = [r for r in rows if r["status"] != "ok"], None
    if unsure:
        kind, tail, _ = run("kernel-suite-baseline", "old", "bin/test", "--json", str(ws / "old.json"),
                            *sorted({r["id"] for r in unsure}))
        stop = ended(kind, "现有的检查跑旧 Kernel（基准）")
        if stop:
            return stop
        old_rows = result_rows(ws, "old.json")
    broken, here = _broken_by_candidate(old_rows, rows)
    aside = f"（另有 {len(here)} 项在这个检查环境里旧 Kernel 也过不了，没有算）" if here else ""
    if broken:
        return "finished", ("现有的检查跑候选没过：没通过的有 " + "、".join(broken[:5])
                            + (f" 等 {len(broken)} 项" if len(broken) > 5 else "") + aside), {}
    skipped = _newly_skipped(old_rows, rows)
    if skipped:
        return "finished", "现有的检查跑候选没过：这些项在候选上被跳过了（旧 Kernel 上没有跳过）：" + "、".join(skipped[:5]), {}
    a["kernel_line"].update(not_runnable_here=here, not_reached=late)
    if late:
        k.record.event("kernel_checks_not_reached", a["id"], tests=late, ran=len(rows))
    if here:
        k.record.event("kernel_checks_not_runnable_here", a["id"], tests=here, ran=len(rows))
    old_tests = True if not st.suite_names else f"只跑了一部分（{'、'.join(st.suite_names)}，{len(rows)} 项）"

    # 三、候选新加的测试：在外层沙箱里跑。这些文件没有经过形状检查，是候选里最不受约束的代码。
    added_count = 0
    if picked.boxed:
        if not os.access(kernel_box.SANDBOX_EXEC, os.X_OK):
            return "finished", f"这台机器上没有 {kernel_box.SANDBOX_EXEC}，起不了外层沙箱；新加的检查不在沙箱外跑", {}
        names = [name for name, _ in picked.boxed]  # bin/test --added 按路径加载时起的模块名，或再加类名
        kind, tail, code = run("kernel-new-tests", "new", "bin/test", "--added", "--json", str(box / "added.json"), *names,
                               boxed=True)
        stop = ended(kind, "新加的检查")
        if stop:
            return stop
        # 这份结果是盒子里的进程写的：只当数据看，名字不合规矩的一律不认。
        mine = [r for r in (result_rows(box, "added.json") or [])
                if isinstance(r["id"], str) and r["id"].startswith(tuple(m + "." for m in names))
                and kernel_line.PLAIN_PATH.fullmatch(r["id"]) and len(r["id"]) <= 200]
        just = tuple(m + "." for m in picked.fresh)
        fresh = [r for r in mine if r["id"].startswith(just)]
        added_count = len(fresh)  # 只数这次新加的，以前装着的也可能跑但不算
        # 这次新加的，被跳过不算通过；以前装着的，跳过照旧
        bad = sorted({r["id"] for r in fresh if r["status"] != "ok"} | {r["id"] for r in mine if r["status"] not in ("ok", "skip")})
        silent = [m for m in names if m in picked.fresh and not any(r["id"].startswith(m + ".") for r in mine)]
        if code != 0 or bad or silent or not mine:
            why = ("没通过的有 " + "、".join(bad[:5])) if bad else (
                f"一项都没跑出来（{'、'.join(silent[:5])}）" if silent or not mine else "检查命令没有正常结束")
            return "finished", (f"候选新加的检查没过：{why}（新加的检查在外层沙箱里跑：只能写一次性目录、不能联网、"
                                "不能起实例；需要这些的检查过不了）"), {}
    k.record.event("kernel_checks_passed", a["id"], ran=len(rows), added=added_count)
    return "finished", "", {"evidence": {"old_tests": old_tests, "new_tests": True, "canary": True, "roundtrip": True},
                            "counts": {"old_tests": len(rows), "new_tests": added_count}}
