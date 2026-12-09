"""版本替换流程（受保护的内核，ADR-0005；任务单 #13）。

一次尝试分四段，段落记在尝试状态的 phase 里，叫停后续做会从停下的那一段接着走：

1. work（干活）：实现区是当前运行版本的全新副本，加上内核放进去的只读文件，是一份完整的项目
   （prepare；ADR-0014）。编排方案用运行版本的代码。编排方案说"做完了、成功"之后，内核把实现区
   复制成候选版本，放在运行版本之外。
   - 碰了归内核的文件：拒绝替换。
   - 和运行版本一模一样：没有候选版本，运行版本不变。
   - 把关区里没有变更说明（change-note.md，空白也不算）：拒绝替换，连检查都不做。
2. verify（确定性检查，便宜，先做）：内核的结构检查，以及在沙箱里运行候选版本自带的全部检查
   （kernel/candidate_checks.py）。不通过就拒绝替换。
3. check（防砖化检查，要花钱，后做）：在另一块现场（work/<尝试>-check）里，用候选版本自己的编排方案、
   照常调用智能体，做内核固定的标准小自改题（kernel/self_check.py），再由内核判分。
   这一段的花费、时长、叫停都算在同一次尝试里，由总控照常管。
4. 通过就换上：候选版本存为新的一版并切换为运行版本；不通过就丢下候选版本，
   运行版本原样保留，并给出大白话失败说明。

退回（rollback）：一条命令把运行版本切到任一旧版本，留记录；旧版本都不删。

规格 #1 的验证还有两项不在这里：把关方的 code-review 与动手方的测试（编排方案，任务单 #14），
以及决定方的检查（甲、乙，任务单 #18）。
SIA 自己写的命令随版本换上、随退回消失：内核总是运行当前运行版本的入口（kernel/own_commands.py，ADR-0015）。
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import os
import signal
import time

from kernel import candidate_checks, filelock, merge, ownership, self_check, versions
from kernel.records import attempt_text, brief

CHANGE_NOTE = "change-note.md"  # 把关方写在把关区根目录的变更说明（规格 #1：由把关方撰写）


def store(kernel) -> versions.VersionStore:
    return versions.VersionStore(kernel.kernel_dir)


def prepare(kernel, a: dict, cfg) -> None:
    """新尝试开工前：确保版本库里有版本，再把当前运行版本复制成实现区。"""
    from kernel import supervisor as sv
    _recover_interrupted(kernel)
    st = store(kernel)
    code_dir = cfg.sia_code_dir or sv.DEFAULT_SIA_CODE_DIR
    seed = st.bootstrap(lambda dest: ownership.build_seed(dest, code_dir))
    if seed:
        kernel.record.event("seed_version_stored", None, version=seed, change_note=versions.SEED_NOTE)
    ws = Path(a["workspace"])
    base = st.current()
    st.fresh_copy(ws / "impl", base)
    ownership.overlay(ws / "impl")
    (ws / "review").mkdir(parents=True)
    a.update(phase="work", base_version=base, code_dir=str(st.tree(base) / "sia"))


def drive(kernel, a: dict, cfg, adapter) -> tuple[int, str]:
    """跑（或续做）一次尝试的全部段落；返回（退出码, 大白话报告）。"""
    from kernel import supervisor as sv
    if a.get("phase", "work") == "work":
        code, text = kernel._drive(a, cfg, adapter)
        if a["status"] != "succeeded" or "base_version" not in a:
            return code, text
        st = store(kernel)
        ws = Path(a["workspace"])
        candidate = st.stage(a["id"], ws / "impl")
        owned = candidate_checks.ownership_problems(candidate)
        if owned:
            return _reject(kernel, a, sv, owned)
        ownership.strip(candidate)
        if st.same_as(candidate, a["base_version"]) and a.get("merge_rounds"):
            # 合并冲突交回之后，这次尝试自己的改动一点都没留下：工作项没做成，不能显示成功（ADR-0016）。
            return _reject(kernel, a, sv, "合并冲突交回动手方之后，这次尝试自己的改动一点都没有留下，"
                                          "工作项没有做成")
        if st.same_as(candidate, a["base_version"]):
            shutil.rmtree(candidate.parent)
            a["phase"] = "done"
            kernel.record.event("no_candidate", a["id"], version=a["base_version"])
            kernel._finish(a, "succeeded", a["reason"])
            return code, (text + f"\n实现区和运行版本相比没有任何改动，所以没有候选版本；"
                                 f"运行版本保持不变，仍是第 {a['base_version']} 版。")
        note = _read_note(ws / "review" / CHANGE_NOTE)
        if not note:
            return _reject(kernel, a, sv, f"没有变更说明：把关方没有在把关区写 {CHANGE_NOTE}（或写的是空的）。"
                                          "没有变更说明的候选版本，内核拒绝替换")
        a.update(phase="verify", change_note=note, work_calls=len(a["calls"]))
        kernel._save(a)
    if a["phase"] == "verify":
        paused = _verify(kernel, a, cfg, sv)
        if paused:
            return paused
        if a["phase"] == "done":
            return sv.EXIT_FAILED, attempt_text(a)
    if a["phase"] != "check":
        return sv.EXIT_FAILED, attempt_text(a)
    code, text = kernel._drive(a, cfg, adapter)
    if a["status"] in sv.PENDING:
        return code, text  # 叫停或到上限：续做时接着做检查
    if a["status"] != "succeeded":
        failure = f"它没做成——{a['reason']}"
    else:
        failure = self_check.verify(kernel, a)
    if failure:
        return _reject(kernel, a, sv, f"防砖化检查没通过：让新版本做内核的标准小自改题，{failure.rstrip('。')}"
                                      + _check_calls(a))
    outcome = _install_in_turn(kernel, a, sv)
    if outcome is None:  # 运行版本已经被别的尝试换过：合上去之后从检查（或交回动手方）重来
        return drive(kernel, a, cfg, adapter)
    return outcome


# ---------------------------------------------------------------- 排队换版本（ADR-0016）

def _install_in_turn(kernel, a: dict, sv) -> tuple[int, str] | None:
    """换版本一次只换一个。运行版本还是出发时那一版就换上；已经换过了，就把这次的改动合到新的
    运行版本上：合得上，合并后的候选版本从确定性检查重新来（返回 None）；合不上，交回这次尝试的
    动手方解决（返回 None，干活一段重新开始）。别的尝试已经换上的改动被盖掉了，就拒绝替换。"""
    st = store(kernel)
    staged = st.candidates / a["id"]
    candidate = staged / "tree"
    with filelock.hold(kernel.kernel_dir / "state" / "install.lock"):
        current = st.current()
        if current == a["base_version"]:
            first = a.get("first_base", current)
            lost = [] if first == current else merge.overwritten(
                st.tree(first), st.tree(current), staged / "original", candidate)
            if lost:
                return _reject(kernel, a, sv, "这个候选版本会盖掉别的尝试已经换上的改动（"
                               + "、".join(lost[:10]) + (" 等" if len(lost) > 10 else "") + "）")
            number = st.install(candidate, a["change_note"], a["spent_usd"], a["id"], a["base_version"])
            a["phase"] = "done"
            kernel.record.event("version_installed", a["id"], version=number, parent=a["base_version"],
                                cost_usd=a["spent_usd"], change_note=a["change_note"])
            kernel._finish(a, "succeeded", f"防砖化检查通过，已换上第 {number} 版。变更说明：{brief(a['change_note'])}"
                                           + _check_calls(a).replace("（", "\n（", 1))
            return sv.EXIT_OK, attempt_text(a)
        if "first_base" not in a:  # 记下最初交出的候选版本，换上之前用它核对没盖掉别人的改动
            shutil.rmtree(staged / "original", ignore_errors=True)
            shutil.copytree(candidate, staged / "original")
            a["first_base"] = a["base_version"]
            kernel._save(a)
        merged = staged / "merged"
        shutil.rmtree(merged, ignore_errors=True)
        conflicts = merge.merge_trees(st.tree(a["base_version"]), candidate, st.tree(current), merged)
    old = a["base_version"]
    if not conflicts:
        previous = staged / "previous"
        shutil.rmtree(previous, ignore_errors=True)
        candidate.rename(previous)
        merged.rename(candidate)
        shutil.rmtree(previous)
        if st.same_as(candidate, current):
            shutil.rmtree(staged)
            a.update(phase="done", base_version=current)
            kernel.record.event("no_candidate", a["id"], version=current)
            kernel._finish(a, "succeeded", f"这次尝试的改动已经都在第 {current} 版里了，没有要换上的；"
                                           f"运行版本保持不变，仍是第 {current} 版。")
            return sv.EXIT_OK, attempt_text(a)
        a.update(base_version=current, phase="verify", rebases=a.get("rebases", 0) + 1)
        kernel.record.event("candidate_rebased", a["id"], version_from=old, version_to=current)
        kernel._save(a)
        return None
    _hand_back(kernel, a, st, merged, current, conflicts)
    shutil.rmtree(merged)
    shutil.rmtree(candidate)  # 干活一段重新走完会重新交出候选版本
    kernel.record.event("merge_conflict", a["id"], version_from=old, version_to=current, paths=conflicts)
    return None


def _hand_back(kernel, a: dict, st, merged: Path, current: int, conflicts: list[str]) -> None:
    """合不上：在新的运行版本上开一块新现场，放进合并结果（含冲突标记），干活一段从头再走一遍
    （动手方解决，把关方审过）。基线是新的运行版本，所以审查副本里是这次尝试的全部改动。"""
    from kernel import workflow_host
    rounds = a.get("merge_rounds", 0) + 1
    ws = Path(a["workspace"]).parent / f"{a['id']}-merge{rounds}"
    shutil.rmtree(ws, ignore_errors=True)
    st.fresh_copy(ws / "impl", current)
    ownership.overlay(ws / "impl")
    (ws / "review").mkdir(parents=True)
    listed = "\n".join(f"- {p}" for p in conflicts)
    note = (f"【内核说明：合并冲突】你做完这项之后，别的尝试已经换上了第 {current} 版，你的改动有些地方和它"
            f"合不上。实现区现在是第 {current} 版加上你的改动；下面这些文件合不上（文本文件里有 <<<<<<< 标记，"
            f"其余的保留了第 {current} 版的样子）：\n{listed}\n请在保留别的尝试的改动的前提下，把这一项的改动"
            "合进去，再交把关方审查。别的尝试已经换上的改动一行都不能丢，否则内核拒绝替换。")
    a.pop("op_memo", None)
    a.update(phase="work", base_version=current, code_dir=str(st.tree(current) / "sia"), workspace=str(ws),
             history=[], merge_rounds=rounds, merge_note=note)
    kernel._save(a)
    workflow_host.ensure_workspace(kernel, a)  # 基线：新的运行版本
    base_files, merged_files = merge.files(st.tree(current)), merge.files(merged)
    for rel in merge.changed(base_files, merged_files):
        target = ws / "impl" / rel
        if rel in merged_files:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(merged_files[rel])
        else:
            target.unlink(missing_ok=True)


def _verify(kernel, a: dict, cfg, sv) -> tuple[int, str] | None:
    """确定性检查。通过就进入防砖化检查（phase=check）；不通过就拒绝（phase=done）；
    被叫停或到时长上限就停在这一段，返回给决定方看的报告（续做时重跑这一段）。"""
    candidate = store(kernel).candidates / a["id"] / "tree"
    from kernel import workflow_host
    timeout, failure = candidate_checks.timeout_from(workflow_host._raw_config(kernel))
    failure = failure or candidate_checks.structure_problems(candidate)
    if not failure:
        kernel._clear_stop()  # 之前没人接的叫停不作用于这一次
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, kernel._on_signal)
        a.update(status="running", reason="", supervisor_pid=os.getpid())
        kernel._save(a)
        kernel.record.event("candidate_checks_started", a["id"])
        start, base = time.monotonic(), a["active_seconds"]
        lim = cfg.limits

        def time_left() -> float:
            return float(lim.per_attempt_seconds) - (base + time.monotonic() - start)

        kind, failure = ("time_limit", "") if time_left() <= 0 else \
            candidate_checks.run(kernel, a, candidate, timeout, time_left)
        a["active_seconds"] = base + time.monotonic() - start
        kernel._clear_stop()
        if kind == "stopped":
            kernel._finish(a, "stopped", sv.STOPPED_REASON)
            return sv.EXIT_PAUSED, attempt_text(a) + "\n" + sv._next_steps("stopped")
        if kind == "time_limit":
            kernel._finish(a, "limit_reached", kernel._time_reason(lim))
            return sv.EXIT_PAUSED, attempt_text(a) + "\n" + sv._next_steps("limit_reached")
    if failure:
        _reject(kernel, a, sv, failure)
        return None
    kernel.record.event("candidate_checks_passed", a["id"])
    task, expect = self_check.new_task()
    again = a.get("merge_rounds", 0) + a.get("rebases", 0)  # 合到新版本后再检查：新现场、新基线
    check_ws = Path(a["workspace"]).parent / f"{a['id']}-check{again or ''}"
    shutil.rmtree(check_ws, ignore_errors=True)
    shutil.copytree(candidate, check_ws / "impl")
    ownership.overlay(check_ws / "impl")  # 防砖化检查也在一份完整的项目上做
    (check_ws / "review").mkdir()
    a.update(phase="check", check={"request": task, "history": [], "workspace": str(check_ws),
                                   "code_dir": str(candidate / "sia"), "expect": expect})
    kernel._save(a)
    kernel.record.event("self_check_started", a["id"], workspace=str(check_ws))
    return None


def _recover_interrupted(kernel) -> None:
    """一段已经做完（状态写成了"已完成"），后面的段落还没走完，内核却意外退出（处理候选版本之前、
    合到新运行版本的途中）：这样的尝试没换上任何东西，改记为失败，免得记录里看起来像成功了。
    还有进程在推进的（并行时别的尝试正处在这一步）不算。"""
    from kernel.supervisor import _pid_alive
    for a in kernel._attempts():
        if (a.get("phase") in ("work", "verify", "check") and a["status"] == "succeeded"
                and not _pid_alive(a.get("supervisor_pid"))):
            a["phase"] = "done"
            kernel._finish(a, "failed", "这次尝试的活做完了，但内核在检查候选版本之前意外退出，没有换上新版本；"
                                        f"运行版本保持不变，仍是第 {a['base_version']} 版。")


def _check_calls(a: dict) -> str:
    first, total = a["work_calls"] + 1, len(a["calls"])
    if total < first:
        return ""
    which = f"第 {first} 次" if total == first else f"第 {first}–{total} 次"
    return f"（下面列出的智能体调用里，{which}是防砖化检查做题用的，花费已算进这次尝试）"


def _read_note(path: Path) -> str:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def _reject(kernel, a: dict, sv, why: str) -> tuple[int, str]:
    a["phase"] = "done"
    shutil.rmtree(store(kernel).candidates / a["id"], ignore_errors=True)
    base = a["base_version"]
    kernel.record.event("candidate_rejected", a["id"], reason=why, version=base)
    kernel._finish(a, "failed", f"{why}。所以没有换上新版本，运行版本保持不变，仍是第 {base} 版。")
    return sv.EXIT_FAILED, attempt_text(a)


# ---------------------------------------------------------------- 退回命令

def rollback(kernel, target: str) -> tuple[int, str]:
    from kernel import supervisor as sv
    m = re.fullmatch(r"\s*(?:v-?)?0*(\d+)\s*", str(target), re.IGNORECASE)
    if not m:
        return sv.EXIT_REFUSED, f"没有退回：{target!r} 不是版本号。请写成数字，例如 `sia rollback 1`。"
    number = int(m.group(1))
    try:
        kernel._lock()
    except sv.Refused:
        return sv.EXIT_REFUSED, "没有退回：现在有一次尝试正在进行。请等它结束，或先用 `sia stop` 叫停。"
    kernel._recover()
    paused = [a for a in kernel._attempts() if a["status"] in sv.PENDING]
    if paused:
        # 停在半路的尝试是在旧的运行版本上做的；续做换上时会把这次退回悄悄盖掉，所以先让决定方定。
        return sv.EXIT_REFUSED, (f"没有退回：第 {paused[0]['number']} 次尝试停在半路。"
                                 "请先用 `sia resume` 续做完，或用 `sia abandon` 放弃，再退回。")
    st = store(kernel)
    have, current = st.numbers(), st.current()
    if number not in have:
        listed = "、".join(f"第 {n} 版" for n in have) or "还没有任何版本"
        return sv.EXIT_REFUSED, f"没有退回：版本库里没有第 {number} 版（现有：{listed}）。"
    if number == current:
        return sv.EXIT_REFUSED, f"没有退回：已经在运行第 {number} 版了。"
    st.set_current(number)
    kernel.record.event("rolled_back", None, version_from=current, version_to=number)
    meta = st.meta(number)
    return sv.EXIT_OK, (f"已退回到第 {number} 版（原来运行的是第 {current} 版）。\n"
                        f"- 这一版换上于 {meta['installed_at']}；变更说明：{brief(meta['change_note'])}\n"
                        f"- 第 {current} 版仍留在版本库里，需要时可以用 `sia rollback {current}` 换回去。\n"
                        f"下一次尝试会从第 {number} 版的全新副本开始。")
