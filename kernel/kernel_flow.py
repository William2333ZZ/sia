"""Kernel Line 的流程（受保护的内核，ADR-0023）：SIA 改自己的 Kernel 时走的那条路。

默认关着：内核配置里不写 `"kernel_line": {"enabled": true}`，就和以前完全一样（碰了 Kernel 文件的候选照旧被拒）。

打开之后，标着 `kernel-line` 的工作项走这条路，一次 Run 分四段（记在尝试状态的 phase 里）：

1. work：实现区是正在运行的那份 Kernel 的完整拷贝（不是 SIA 的运行版本）。实例照常干活、把关方照常审。
2. kernel_verify：冻结候选，记下整棵树的指纹；静态把关（kernel/kernel_line.py）。没过就拒绝。
3. kernel_waiting：摘要（kernel/kernel_summary.py）交到“等批准”（kernel/kernel_approval.py），
   配了 GitHub 发布就推 `kernel/<Run>` 分支、对 master 开 PR。Run 停下，不计时不花钱，让出工位。
   批准人按指纹批（`sia approve-kernel`）或否（`sia reject-kernel`）；这个文件里没有任何一处替批准人批。
4. 批准之后由派活进程接着做：指纹再核一遍、用当时正在运行的那份 Kernel 的名单再把一次关，然后才第一次
   运行候选的代码——走过去再走回来（新 Kernel 完整做一次演练）、现有的测试跑候选、候选新加的测试。
   全过才合并 PR、把候选存进 Kernel 存储并滚动换上；有一项没过就拒绝，什么都不换。之后归看护程序（guard/）管试用期。

**批准之前，候选的代码一行都不运行。** 原因是实测出来的：macOS 上沙箱里的进程不能再起沙箱，而 Kernel 做一次 Run、
以及大部分测试，都要起沙箱；所以候选没法在沙箱里演练。这些检查只能在沙箱外跑，也就只能等批准之后。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from kernel import filelock, kernel_approval, kernel_line, kernel_summary, kernels, publish
from kernel.limits import ConfigError
from kernel.records import attempt_text, brief

KIND = "kernel"
LABEL = "kernel-line"
STAGE_DROP = ("tests/results/",)  # 跑检查时留下的耗时记录：不是改动，冻结候选时不带（基线里有的照旧保留）
SUITE = ("bin", "test")
DAY_SECONDS = 86400


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    approver: str = kernel_approval.DEFAULT_MODE
    # 配了 GitHub 发布时：等批准前开 PR，批准后合并进 base_branch。写 false 就只在本机换。
    publish: bool = True
    base_branch: str = "master"
    branch_prefix: str = "kernel/"
    max_waiting: int = 1          # 同时最多几个候选等批准
    per_day: int = 3              # 24 小时里最多交几个候选去等批准
    require_guard: bool = True    # 看护程序不在位就不换上（批准照记，等它在位）
    checks_timeout_seconds: int = 3600  # 批准之后的每一项检查最多跑多久
    # 只跑名字以这些前缀开头的现有测试（给测试和演练用）。写了它，“现有的检查跑新 Kernel”就不算数：
    # 摘要里会写明只跑了一部分，checks 档也不会放行。
    suite_names: tuple = ()


_MINIMUM = {"max_waiting": 1, "per_day": 1, "checks_timeout_seconds": 10}


def settings(raw: dict) -> tuple[Settings, str]:
    """内核配置里的 kernel_line。写得不对就当没开，并返回该怎么改（大白话）。"""
    spec = raw.get("kernel_line") if isinstance(raw, dict) else None
    off = Settings()
    if spec is None:
        return off, ""
    if not isinstance(spec, dict):
        return off, "内核配置里的 kernel_line 要写成一个对象，例如 {\"enabled\": true}；现在 Kernel Line 没有开。"
    unknown = sorted(set(spec) - set(Settings.__dataclass_fields__))
    if unknown:
        return off, (f"内核配置里的 kernel_line 有不认识的项：{'、'.join(unknown)}"
                     f"（认识的有 {'、'.join(Settings.__dataclass_fields__)}）；现在 Kernel Line 没有开。")
    for key in ("enabled", "publish", "require_guard"):
        if not isinstance(spec.get(key, False), bool):
            return off, f"内核配置里的 kernel_line.{key} 必须写 true 或 false；现在 Kernel Line 没有开。"
    for key, least in _MINIMUM.items():
        v = spec.get(key, getattr(off, key))
        if isinstance(v, bool) or not isinstance(v, int) or v < least:
            return off, f"内核配置里的 kernel_line.{key} 写的是 {v!r}，必须是不小于 {least} 的整数；现在 Kernel Line 没有开。"
    mode, wrong = kernel_approval.mode_from(raw)
    if wrong:
        return off, wrong + "；现在 Kernel Line 没有开。"
    for key in ("base_branch", "branch_prefix"):
        v = spec.get(key, getattr(off, key))
        if not isinstance(v, str) or not publish._BRANCH_NAME.match(v) or ".." in v:
            return off, f"内核配置里的 kernel_line.{key} 写的是 {v!r}，不能当分支名用；现在 Kernel Line 没有开。"
    names = spec.get("suite_names", [])
    if not isinstance(names, list) or not all(isinstance(n, str) and n.startswith("tests.") for n in names):
        return off, "内核配置里的 kernel_line.suite_names 要写成一组以 tests. 开头的名字；现在 Kernel Line 没有开。"
    return Settings(**{**spec, "approver": mode, "suite_names": tuple(names)}), ""


def _settings(k) -> Settings:
    return settings(publish._raw(k))[0]


def state_dir(k) -> Path:
    return kernel_approval.state_dir(k.kernel_dir)


def _candidate(k, a: dict) -> Path:
    return state_dir(k) / "candidates" / a["id"] / "tree"


# ====================================================================== 开工：实现区换成 Kernel 的完整拷贝

def prepare(k, a: dict) -> None:
    """version_flow.prepare 的最后一步。不是 Kernel Line 的 Run（没开、或工作项没标 kernel-line）什么也不做。"""
    item = a.get("item") or {}
    if LABEL not in (item.get("labels") or ()):
        return
    cfg, _ = settings(publish._raw(k))
    if not cfg.enabled:
        return
    a.update(kind=KIND, kernel_line={"approver": cfg.approver})
    base = kernels.current(k)
    root = kernels.path_of(k, base)
    if root is None:
        a["kernel_refused"] = ("Kernel Line 要以 Kernel 存储里正在运行的那一份为起点，但现在运行的 Kernel 不在存储里。"
                               "请决定方先运行一次 `sia switch-kernel <版本> --repo <内核仓库>`")
        return
    waiting = [p for p in kernel_approval.pending(state_dir(k))]
    if len(waiting) >= cfg.max_waiting:
        a["kernel_refused"] = (f"已经有 {len(waiting)} 个 Kernel 改动在等批准（上限 {cfg.max_waiting} 个）："
                               + "、".join(p["run"] for p in waiting) + "。等批准人处理完再做这一项")
        return
    recent = [r for r in kernel_approval.records(state_dir(k))
              if r.get("kind") == "submitted" and time.time() - kernels_time(r) < DAY_SECONDS]
    if len(recent) >= cfg.per_day:
        a["kernel_refused"] = f"最近 24 小时已经交了 {len(recent)} 个 Kernel 改动去等批准（上限 {cfg.per_day} 个），明天再做这一项"
        return
    impl = Path(a["workspace"]) / "impl"
    shutil.rmtree(impl, ignore_errors=True)
    shutil.copytree(root, impl, symlinks=True, ignore=shutil.ignore_patterns(*kernel_line.ownership.NOISE))
    a.pop("kernel_visible", None)
    a["kernel_line"]["base"] = base
    k.record.event("kernel_line_started", a["id"], kernel=base)


def kernels_time(rec: dict) -> float:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(rec.get("time"))).timestamp()
    except ValueError:
        return 0.0


# ====================================================================== 一次 Kernel Line 的 Run

def drive(k, a: dict, cfg, adapter) -> tuple[int, str]:
    """version_flow.drive 在 kind == "kernel" 时转到这里。返回（退出码, 大白话报告）。"""
    from kernel import supervisor as sv
    if a.get("kernel_refused"):
        a["phase"] = "done"
        k._finish(a, "failed", a["kernel_refused"] + "。")
        return sv.EXIT_FAILED, attempt_text(a)
    if a.get("phase", "work") == "work":
        code, text = k._drive(a, cfg, adapter)
        if a["status"] != "succeeded":
            return code, text
        a["phase"] = "kernel_verify"
        k._save(a)
    if a["phase"] == "kernel_verify":
        outcome = _verify(k, a, cfg, sv)
        if outcome is not None:
            return outcome
    if a["phase"] == "kernel_waiting":
        return _settle(k, a, sv)
    return sv.EXIT_FAILED, attempt_text(a)


def _reject(k, a: dict, sv, why: str) -> tuple[int, str]:
    a["phase"] = "done"
    line = a.get("kernel_line", {})
    kernel_approval.withdraw(state_dir(k), a["id"])
    _close_pr(k, a, why)
    shutil.rmtree(_candidate(k, a).parent, ignore_errors=True)
    k.record.event("kernel_candidate_rejected", a["id"], reason=brief(why, 500), kernel=line.get("base"))
    k._finish(a, "failed", f"{why.rstrip('。')}。所以没有换 Kernel，正在运行的仍是 {kernels.current(k)}。")
    return sv.EXIT_FAILED, attempt_text(a)


def _pause(k, a: dict, sv, status: str, reason: str) -> tuple[int, str]:
    k._finish(a, status, reason)
    return sv.EXIT_PAUSED, attempt_text(a) + "\n" + sv._next_steps(status)


def _stage(k, a: dict, base: Path) -> Path:
    """把实现区冻结成候选，放进 Kernel 存储（实例之后再怎么动实现区都不影响它）。"""
    impl, dest = Path(a["workspace"]) / "impl", _candidate(k, a)
    shutil.rmtree(dest.parent, ignore_errors=True)
    dest.parent.mkdir(parents=True)
    shutil.copytree(impl, dest, symlinks=True, ignore=shutil.ignore_patterns(*kernel_line.ownership.NOISE))
    for rel in kernel_line.files(dest):
        if rel.startswith(STAGE_DROP) and not (base / rel).exists():
            (dest / rel).unlink()
    return dest


def _verify(k, a: dict, cfg, sv) -> tuple[int, str] | None:
    """冻结、把关、交到“等批准”。不运行候选的任何代码。返回 None 表示已经进了 kernel_waiting，接着往下走。"""
    line, st = a["kernel_line"], _settings(k)
    base = kernels.path_of(k, line["base"])
    if base is None:
        return _reject(k, a, sv, f"这次 Run 开工时的那份 Kernel（{line['base']}）已经不在 Kernel 存储里")
    cand = _stage(k, a, base)
    if kernel_approval.fingerprint(cand) == kernel_approval.fingerprint(base):
        shutil.rmtree(cand.parent, ignore_errors=True)
        a["phase"] = "done"
        k.record.event("no_candidate", a["id"], kernel=line["base"])
        k._finish(a, "succeeded", a["reason"])
        return sv.EXIT_OK, attempt_text(a) + f"\n实现区和正在运行的 Kernel 相比没有任何改动，所以没有候选；Kernel 仍是 {line['base']}。"
    problems = kernel_line.gate(base, cand)
    if problems:
        shown = "；".join(problems[:8]) + (f"；……还有 {len(problems) - 8} 条" if len(problems) > 8 else "")
        return _reject(k, a, sv, f"Kernel Line 的静态把关没过：{shown}")
    fp = kernel_approval.fingerprint(cand)
    k.record.event("kernel_gate_passed", a["id"], fingerprint=fp[:12])
    evidence = {"gate": True, "guard": kernel_approval.guard_in_place(k.kernel_dir)}
    claim = _read(Path(a["workspace"]) / "review" / "change-note.md")
    summary = kernel_summary.write(base, cand, run=a["id"], evidence=evidence, claim=claim, home=str(k.home),
                                   later=AFTER_APPROVAL)
    kernel_approval.submit(state_dir(k), run=a["id"], fingerprint=fp, summary=summary, evidence=evidence)
    line.update(fingerprint=fp, evidence=evidence)
    a["phase"] = "kernel_waiting"
    k._save(a)
    k.record.event("kernel_candidate_submitted", a["id"], fingerprint=fp[:12], approver=st.approver, evidence=evidence)
    try:
        _open_pr(k, a, st, base, cand, summary)
    except ConfigError as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
        return _pause(k, a, sv, "stopped", f"候选已经交到等批准，但 GitHub 上的 PR 没开成：{e}。用 `sia resume` 再试一次。")
    return None


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


# ====================================================================== 批准之后、换上之前的检查（在沙箱外运行候选的代码）

AFTER_APPROVAL = ("old_tests", "new_tests", "canary", "roundtrip")


def _run(k, argv: list[str], cwd: Path, log: Path, timeout: float, time_left) -> tuple[str, int]:
    """跑一条检查命令，输出写进 log。返回（结局, 退出码）；结局：finished / timeout / stopped / time_limit。
    叫停（`sia stop`）和每 Run 的时长上限照常管着它。"""
    import subprocess
    env = {key: v for key, v in os.environ.items() if key != "SIA_HOME"}
    with open(log, "w") as out:
        proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, start_new_session=True)
        deadline, kind = time.monotonic() + timeout, "finished"
        while proc.poll() is None:
            if k._stop_requested():
                kind = "stopped"
            elif time_left() <= 0:
                kind = "time_limit"
            elif time.monotonic() >= deadline:
                kind = "timeout"
            if kind != "finished":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                break
            time.sleep(0.2)
    return kind, proc.returncode


def _rows(path: Path) -> list[dict] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    ok = isinstance(data, list) and all(isinstance(r, dict) and "id" in r and "status" in r for r in data)
    return [r for r in data if not r.get("fixture")] if ok else None


def _checks(k, a: dict, base: Path, cand: Path, st: Settings, time_left) -> tuple[str, str, dict]:
    """返回（结局, 没过的原因, {"evidence":…, "counts":…}）。结局：finished / stopped / time_limit。"""
    import sys
    old_files, new_files = kernel_line.files(base), kernel_line.files(cand)
    added_tests = sorted(r for r in new_files if r not in old_files and r.startswith("tests/") and r.endswith(".py"))
    ws = Path(a["workspace"]).parent / f"{a['id']}-kcheck"
    shutil.rmtree(ws, ignore_errors=True)
    ignore = shutil.ignore_patterns(*kernel_line.ownership.NOISE)
    for name, src in (("old", base), ("new", cand), ("mix", cand)):
        shutil.copytree(src, ws / name, symlinks=True, ignore=ignore)
    for rel in added_tests:  # 现有的测试跑候选时，候选新加的测试不在场（它们另跑）
        (ws / "mix" / rel).unlink()
    logs = Path(a.get("log_dir") or k.runs_dir / a["id"])
    logs.mkdir(parents=True, exist_ok=True)
    k.record.event("kernel_checks_started", a["id"], added_tests=added_tests, suite_names=list(st.suite_names))

    def run(label: str, cwd: str, *argv: str) -> tuple[str, str, int]:
        log = logs / f"{len(list(logs.glob('*.out'))) + 1:03d}-{label}.out"
        kind, code = _run(k, [sys.executable, *argv], ws / cwd, log, float(st.checks_timeout_seconds), time_left)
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

    # 二、现有的测试跑候选：必须全部通过（并行时没过的组，bin/test 自己会单独再跑一遍）。
    if not (ws / "mix" / SUITE[0] / SUITE[1]).is_file():
        return "finished", "这份 Kernel 没有 bin/test，没法做“现有的检查跑新 Kernel”", {}
    kind, tail, code = run("kernel-suite", "mix", "bin/test", "--json", str(ws / "mix.json"), *st.suite_names)
    stop = ended(kind, "现有的检查跑候选")
    if stop:
        return stop
    rows = _rows(ws / "mix.json")
    bad = sorted(r["id"] for r in rows or [] if r["status"] not in ("ok", "skip"))
    if code != 0 or not rows or bad:
        why = ("没通过的有 " + "、".join(bad[:5]) + (f" 等 {len(bad)} 项" if len(bad) > 5 else "")) if bad \
            else "检查没有正常跑完：" + brief(tail, 400)
        return "finished", f"现有的检查跑候选没过：{why}", {}
    old_tests = True if not st.suite_names else f"只跑了一部分（{'、'.join(st.suite_names)}，{len(rows)} 项）"

    # 三、候选新加的测试。
    added_count = 0
    if added_tests:
        mods = [r[:-3].replace("/", ".") for r in added_tests]
        kind, tail, code = run("kernel-new-tests", "new", "bin/test", "--json", str(ws / "added.json"), *mods)
        stop = ended(kind, "新加的检查")
        if stop:
            return stop
        mine = [r for r in (_rows(ws / "added.json") or []) if r["id"].startswith(tuple(m + "." for m in mods))]
        added_count = len(mine)
        bad = sorted(r["id"] for r in mine if r["status"] != "ok")
        if code != 0 or bad or not mine:
            why = ("没通过的有 " + "、".join(bad[:5])) if bad else ("一项都没跑出来" if not mine else "检查命令没有正常结束")
            return "finished", f"候选新加的检查没过：{why}", {}
    shutil.rmtree(ws, ignore_errors=True)
    k.record.event("kernel_checks_passed", a["id"], ran=len(rows), added=added_count)
    return "finished", "", {"evidence": {"old_tests": old_tests, "new_tests": True, "canary": True, "roundtrip": True},
                            "counts": {"old_tests": len(rows), "new_tests": added_count}}


# ====================================================================== 等批准、换上

def holding(k, a: dict) -> bool:
    """这个停着的 Run 是不是 Kernel Line 上还不能接着做的（派活循环问）：还没有批准或否决，
    或者批了但看护程序不在位。checks 档下检查全过的不算等。"""
    if a.get("kind") != KIND or a.get("phase") != "kernel_waiting" or a.get("status") != "waiting":
        return False
    line, st = a.get("kernel_line", {}), _settings(k)
    last = kernel_approval.verdict_for(state_dir(k), a["id"], line.get("fingerprint", ""))
    if last is None:
        return not (st.approver == "checks" and kernel_approval.auto_verdict(_evidence(k, line))[0])
    if last["verdict"] != "approve":
        return False
    return st.require_guard and not kernel_approval.guard_in_place(k.kernel_dir)


def _evidence(k, line: dict) -> dict:
    return {**(line.get("evidence") or {}), "guard": kernel_approval.guard_in_place(k.kernel_dir)}


def _settle(k, a: dict, sv) -> tuple[int, str]:
    line, st = a["kernel_line"], _settings(k)
    d, fp = state_dir(k), line["fingerprint"]
    if line.get("installed") and kernels.current(k) == line["installed"]:
        return _installed(k, a, sv)  # 上次换到最后一步进程没了：已经换上，补上收尾
    cand = _candidate(k, a)
    if not cand.is_dir() or kernel_approval.fingerprint(cand) != fp:
        return _reject(k, a, sv, "存着的候选和交去等批准时的指纹对不上（被动过或丢了），批准作废")
    verdict = kernel_approval.decide(d, a["id"], fp, st.approver, _evidence(k, line))
    if verdict.waiting:
        return _pause(k, a, sv, "waiting", f"候选 Kernel 已经冻结（指纹 {fp[:12]}），{verdict.note}。"
                      f"看摘要：`sia kernel-pending`；批：`sia approve-kernel {a['id']} {fp[:12]}`；"
                      f"否：`sia reject-kernel {a['id']} {fp[:12]} \"原因\"`")
    if not verdict.approved:
        return _reject(k, a, sv, f"批准人没有批准这个 Kernel 改动（{verdict.note}）")
    if st.require_guard and not kernel_approval.guard_in_place(k.kernel_dir):
        return _pause(k, a, sv, "waiting", f"候选 Kernel 已经批准（{verdict.note}），但看护程序不在位，所以先不换上："
                      f"装好并启动看护程序（`python3 -m guard install --home {k.home}`，再加载定时任务）之后会自己接着做")
    base = kernels.path_of(k, line["base"])
    if kernels.current(k) != line["base"] or base is None:
        return _reject(k, a, sv, f"等批准的这段时间 Kernel 换过了（{line['base']} → {kernels.current(k)}），"
                                 "候选是照旧的那一份改的，不能直接换上；请重新做这一项")
    problems = kernel_line.gate(base, cand)  # 运行候选的代码之前再把一次关
    if problems:
        return _reject(k, a, sv, "批准之后再把一次关没过：" + "；".join(problems[:5]))
    # 批准了，才第一次运行候选的代码（在沙箱外）：三项检查全过才往下走。
    k._clear_stop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, k._on_signal)
    a.update(status="running", reason="", supervisor_pid=os.getpid())
    k._save(a)
    cfg = k._config()[0]
    start, spent = time.monotonic(), a["active_seconds"]

    def time_left() -> float:
        return float(cfg.limits.per_attempt_seconds) - (spent + time.monotonic() - start)

    if line.get("checked") != fp:  # 这棵树已经查过（例如合并没成、续做）就不再查一遍
        kind, failure, found = ("time_limit", "", {}) if time_left() <= 0 else _checks(k, a, base, cand, st, time_left)
        a["active_seconds"] = spent + time.monotonic() - start
        k._clear_stop()
        if kind == "stopped":
            return _pause(k, a, sv, "stopped", sv.STOPPED_REASON)
        if kind == "time_limit":
            return _pause(k, a, sv, "limit_reached", k._time_reason(cfg.limits))
        if failure:
            return _reject(k, a, sv, f"批准之后、换上之前的检查没过：{failure}")
        line.update(evidence={**line.get("evidence", {}), **found["evidence"]}, counts=found["counts"], checked=fp)
        k._save(a)
        kernel_approval.note_checks(d, a["id"], fp, line["evidence"], found["counts"])
    with filelock.hold(kernels.store(k).parent / "kernels.lock"):
        current = kernels.current(k)
        if current != line["base"]:
            return _reject(k, a, sv, f"等批准的这段时间 Kernel 换过了（{line['base']} → {current}），"
                                     "候选是照旧的那一份改的，不能直接换上；请重新做这一项")
        base = kernels.path_of(k, current)
        problems = kernel_line.gate(base, cand)  # 再把一次关：用此刻正在运行的那份的名单
        if problems:
            return _reject(k, a, sv, "换上之前再把一次关没过：" + "；".join(problems[:5]))
        if kernels.format_of(base) != kernels.format_of(cand):
            return _reject(k, a, sv, "候选改了状态格式，Kernel Line 不换这样的 Kernel")
        try:
            _merge_pr(k, a, st, base, cand, verdict.note)
        except ConfigError as e:
            k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
            return _pause(k, a, sv, "stopped", f"候选已经批准，但 GitHub 上的 PR 没合并成：{e}。没有换 Kernel；用 `sia resume` 再试一次。")
        kid = f"kl-{a['id']}-{fp[:8]}"
        state = kernels.state(k)

        def fill(tmp: Path) -> None:
            shutil.copytree(cand, tmp, symlinks=True, dirs_exist_ok=True)

        kernels._install_tree(k, kid, fill, {"ref": f"{st.branch_prefix}{a['id']}", "fingerprint": fp, "from": current,
                                             "repo": state.get("repo"), "approved_by": verdict.by})
        line.update(installed=kid, replaced=current, approved=verdict.note)
        k._save(a)  # 先记下要换成哪一份：下面换到一半进程没了，续做时认得出已经换上
        state.update(previous=current, current=kid, pending=None, switched_at=time.time())
        kernels._save_state(k, state)
    k.record.event("kernel_switched", a["id"], kernel=kid, previous=current, mode="kernel_line",
                   fingerprint=fp[:12], approved_by=verdict.by)
    return _installed(k, a, sv)


def _installed(k, a: dict, sv) -> tuple[int, str]:
    line = a["kernel_line"]
    kernel_approval.withdraw(state_dir(k), a["id"])
    shutil.rmtree(_candidate(k, a).parent, ignore_errors=True)
    a["phase"] = "done"
    k._finish(a, "succeeded", f"Kernel 改动已经批准并换上（{line['approved']}）：{line['replaced']} → {line['installed']}。"
              "新开工的 Run 用新 Kernel，派活进程下一轮自己换过去；之后是试用期，出问题由看护程序换回上一份好的。"
              "手动回去：`sia switch-kernel --back`。")
    return sv.EXIT_OK, attempt_text(a)


# ====================================================================== GitHub：kernel/<Run> 分支、对 master 的 PR

def _publishing(k, st: Settings) -> bool:
    return st.publish and publish.settings(publish._raw(k)) is not None


def _changed(base: Path, cand: Path) -> list[str]:
    old, new = kernel_line.files(base), kernel_line.files(cand)
    return sorted(r for r in new if old.get(r) != new[r])  # 把关不许删文件，所以只有改的和新加的


def _push_branch(k, a: dict, st: Settings, base: Path, cand: Path, gh) -> str:
    """在 base_branch 的头上加一个提交（只带这次改的文件），推到 kernel/<Run>。返回提交号。

    base_branch 上这些文件必须和正在运行的 Kernel 里的一样（新加的文件必须还不存在），否则不推：
    那说明 master 和正在运行的 Kernel 已经不是一回事，合进去会盖掉别人的改动。"""
    repo = state_dir(k) / "git"
    publish._init_repo(repo)
    url, auth = gh.git_remote()

    def git(*args: str, **kw) -> str:
        return publish._git(repo, *auth, *args, **kw)

    if not git("ls-remote", url, f"refs/heads/{st.base_branch}").strip():
        raise ConfigError(f"GitHub 上没有 {st.base_branch} 分支")
    git("fetch", "-q", "--no-tags", url, f"+refs/heads/{st.base_branch}:refs/remotes/origin/{st.base_branch}")
    head = git("rev-parse", f"refs/remotes/origin/{st.base_branch}").strip()
    listed = {}
    for entry in git("ls-tree", "-r", "-z", head).split("\0"):
        if entry:
            meta, rel = entry.split("\t", 1)
            listed[rel] = meta.split()[2]
    changed = _changed(base, cand)
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        git("read-tree", head, index=index)
        for rel in changed:
            was = git("hash-object", "--", str(base / rel)).strip() if (base / rel).is_file() else None
            if listed.get(rel) != was:
                raise ConfigError(f"{st.base_branch} 上的 {rel} 和正在运行的 Kernel 里的不一样"
                                  f"（{st.base_branch} 和正在运行的 Kernel 不是同一份），所以不往上合")
            blob = git("hash-object", "-w", "--", str(cand / rel)).strip()
            mode = "100755" if os.access(cand / rel, os.X_OK) else "100644"
            git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{rel}", index=index)
        tree = git("write-tree", index=index).strip()
    message = (f"Kernel Line：{brief(a['request'], 60)}（{a['id']}）\n\n改动的文件：" + "、".join(changed)
               + f"\n候选指纹：{a['kernel_line']['fingerprint']}\n")
    sha = git("commit-tree", tree, "-p", head, stdin=message).strip()
    git("push", "-q", "--force", url, f"{sha}:refs/heads/{st.branch_prefix}{a['id']}")
    return sha


def _open_pr(k, a: dict, st: Settings, base: Path, cand: Path, summary: str) -> None:
    if not _publishing(k, st):
        return
    from kernel import workflow_host
    gh = workflow_host.channel(k)
    line = a["kernel_line"]
    line["head"] = _push_branch(k, a, st, base, cand, gh)
    branch = f"{st.branch_prefix}{a['id']}"
    number = gh.find_pr(branch)
    title = f"Kernel Line：{brief(a['request'], 60)}（{a['id']}）"
    if number is None or (gh.get_pr(number) or {}).get("state") != "open":
        number = gh.open_pr(title, summary, branch, st.base_branch)
    else:
        gh.edit_pr(number, title, summary)
    line["pr"] = number
    k._save(a)
    k.record.event("kernel_pr_opened", a["id"], pr=number, branch=branch)


def _merge_pr(k, a: dict, st: Settings, base: Path, cand: Path, note: str) -> None:
    if not _publishing(k, st):
        return
    from kernel import workflow_host
    gh = workflow_host.channel(k)
    line = a["kernel_line"]
    if line.get("merged"):
        return
    if not line.get("pr"):
        _open_pr(k, a, st, base, cand, _read(state_dir(k) / "pending" / f"{a['id']}.json") or "见批准记录")
    line["head"] = _push_branch(k, a, st, base, cand, gh)  # master 这期间可能动过：重新对着它的头做一次
    gh.merge_pr(line["pr"], line["head"], f"Kernel Line：{brief(a['request'], 60)}（{a['id']}）",
                f"批准：{note}\n候选指纹：{line['fingerprint']}")
    line["merged"] = True
    k._save(a)
    k.record.event("kernel_pr_merged", a["id"], pr=line["pr"])


def _close_pr(k, a: dict, why: str) -> None:
    line = a.get("kernel_line", {})
    if not line.get("pr") or line.get("merged"):
        return
    try:
        from kernel import workflow_host
        workflow_host.channel(k).close_pr(line["pr"], f"没有换上：{why}")
    except (ConfigError, KeyError) as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))


# ====================================================================== 派活循环每轮看一眼

def catch_up(k, dm) -> None:
    """撤掉没人等的候选（它的 Run 被放弃了）；把看护程序新写的告警转给决定方。出错不挡派活。"""
    try:
        d = state_dir(k)
        runs = {a["id"]: a for a in k._attempts() if a.get("kind") == KIND}
        for p in kernel_approval.pending(d):
            a = runs.get(p["run"])
            if a is None or a["status"] in ("abandoned", "failed", "succeeded"):
                kernel_approval.withdraw(d, p["run"])
                if a is not None:
                    _close_pr(k, a, "这次 Run 已经结束或被放弃")
                    shutil.rmtree(_candidate(k, a).parent, ignore_errors=True)
                k.record.event("kernel_candidate_withdrawn", p["run"])
        alert, seen_file = k.kernel_dir / "guard" / "ALERT.md", d / "alerts-seen"
        if alert.is_file():
            text = alert.read_text(encoding="utf-8", errors="replace")
            try:
                seen = int(seen_file.read_text())
            except (OSError, ValueError):
                seen = 0
            if len(text) > seen:
                dm.report("看护程序的告警（Kernel 试用期）：\n\n" + text[seen:].strip())
                d.mkdir(parents=True, exist_ok=True)
                filelock.replace_text(seen_file, str(len(text)))
                k.record.event("guard_alert_reported", None)
    except (OSError, ValueError, ConfigError) as e:
        k.record.event("kernel_line_catch_up_failed", None, error=brief(str(e), 300))


# ====================================================================== 批准人的命令

def command(k, cmd: str, run: str | None, fingerprint: str | None, note: str) -> tuple[int, str]:
    """`sia kernel-pending`、`sia approve-kernel <Run> <指纹> [说明]`、`sia reject-kernel <Run> <指纹> <原因>`。"""
    d = state_dir(k)
    if cmd == "kernel-pending":
        waiting = kernel_approval.pending(d)
        if not waiting:
            return 0, "没有等批准的 Kernel 改动。"
        parts = [f"有 {len(waiting)} 个 Kernel 改动在等批准："]
        for p in waiting:
            parts += ["", "=" * 60, p["summary"].rstrip()]
        return 0, "\n".join(parts)
    a = next((x for x in k._attempts() if x["id"] == run), None)
    if a is None or a.get("kind") != KIND or a.get("phase") != "kernel_waiting" or a["status"] != "waiting":
        return 2, f"没有记下：{run} 不是一个正在等批准的 Kernel 改动（`sia kernel-pending` 查看）。"
    if cmd == "reject-kernel" and not note.strip():
        return 2, "没有记下：否掉要写原因。"
    # 记批准只有一个入口：kernel_approval 自己的命令。这里只是转过去（有测试把守：Kernel 里别处不许直接记）。
    import contextlib
    import io
    verb = "approve" if cmd == "approve-kernel" else "reject"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = kernel_approval.main([verb, run, fingerprint or "", "--home", str(k.home), "--note", note])
    if code != 0:
        return code, out.getvalue().strip()
    k.record.event("kernel_verdict_given", run, verdict=verb, fingerprint=(fingerprint or "")[:12])
    tail = ("它会自己接着做（再把一次关、合并、换上）" if verb == "approve" else "它会自己收尾")
    return 0, (out.getvalue().strip() + f"\n`sia serve` 正在运行的话{tail}；没在运行就用 `sia resume {a['number']}`。")
