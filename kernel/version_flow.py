"""版本替换流程（受保护的内核，ADR-0005；任务单 #13）。

一次尝试分三段，段落记在尝试状态的 phase 里，叫停后续做会从停下的那一段接着走：

1. work（干活）：实现区是当前运行版本的全新副本（prepare）；编排方案用运行版本的代码。
   编排方案说"做完了、成功"之后，内核把实现区复制成候选版本，放在运行版本之外。
   - 和运行版本一模一样：没有候选版本，运行版本不变。
   - 把关区里没有变更说明（change-note.md，空白也不算）：拒绝替换，连检查都不做。
2. check（防砖化检查）：在另一块现场（work/<尝试>-check）里，用候选版本自己的编排方案、
   照常调用智能体，做内核固定的标准小自改题（kernel/self_check.py），再由内核判分。
   这一段的花费、时长、叫停都算在同一次尝试里，由总控照常管。
3. 通过就换上：候选版本存为新的一版并切换为运行版本；不通过就丢下候选版本，
   运行版本原样保留，并给出大白话失败说明。

退回（rollback）：一条命令把运行版本切到任一旧版本，留记录；旧版本都不删。

规格 #1 的验证还有两项不在这里：把关方的 code-review 与动手方的测试（编排方案，任务单 #14），
以及决定方的检查（甲、乙，任务单 #18）。
SIA 自己写的命令怎样接到 `sia` 命令行、怎样拿到只读查询接口的数据，还没有定，留给之后的
内核变更申请（只读查询接口见 kernel/query.py）。
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from kernel import self_check, versions
from kernel.records import attempt_text, brief

CHANGE_NOTE = "change-note.md"  # 把关方写在把关区根目录的变更说明（规格 #1：由把关方撰写）


def store(kernel) -> versions.VersionStore:
    return versions.VersionStore(kernel.kernel_dir)


def prepare(kernel, a: dict, cfg) -> None:
    """新尝试开工前：确保版本库里有版本，再把当前运行版本复制成实现区。"""
    from kernel import supervisor as sv
    _recover_interrupted(kernel)
    st = store(kernel)
    seed = st.bootstrap(cfg.sia_code_dir or sv.DEFAULT_SIA_CODE_DIR)
    if seed:
        kernel.record.event("seed_version_stored", None, version=seed, change_note=versions.SEED_NOTE)
    ws = Path(a["workspace"])
    base = st.current()
    st.fresh_copy(ws / "impl")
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
        task, expect = self_check.new_task()
        check_ws = ws.parent / f"{a['id']}-check"
        shutil.rmtree(check_ws, ignore_errors=True)
        shutil.copytree(candidate, check_ws / "impl")
        (check_ws / "review").mkdir()
        a.update(phase="check", change_note=note, work_calls=len(a["calls"]),
                 check={"request": task, "history": [], "workspace": str(check_ws),
                        "code_dir": str(candidate / "sia"), "expect": expect})
        kernel._save(a)
        kernel.record.event("self_check_started", a["id"], workspace=str(check_ws))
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
    st = store(kernel)
    number = st.install(st.candidates / a["id"] / "tree", a["change_note"], a["spent_usd"], a["id"],
                        a["base_version"])
    a["phase"] = "done"
    kernel.record.event("version_installed", a["id"], version=number, parent=a["base_version"],
                        cost_usd=a["spent_usd"], change_note=a["change_note"])
    kernel._finish(a, "succeeded", f"防砖化检查通过，已换上第 {number} 版。变更说明：{brief(a['change_note'])}"
                                   + _check_calls(a).replace("（", "\n（", 1))
    return sv.EXIT_OK, attempt_text(a)


def _recover_interrupted(kernel) -> None:
    """干活一段已经做完（状态写成了"已完成"），内核却在处理候选版本之前意外退出：
    这样的尝试没换上任何东西，改记为失败，免得记录里看起来像成功了。"""
    for a in kernel._attempts():
        if a.get("phase") == "work" and a["status"] == "succeeded":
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
