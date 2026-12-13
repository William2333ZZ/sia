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

**批准之前，候选的代码不在沙箱外运行。** 原因是实测出来的：macOS 上沙箱里的进程不能再起沙箱，而 Kernel 做一次 Run、
以及大部分测试，都要起沙箱；所以候选没法在沙箱里演练。这些检查只能在沙箱外跑，也就只能等批准之后。
Before approval it runs only in the outer box (_side): the touched core files' pinned tests before the core review,
and, before the review, the existing tests directly related to the change, for the reviewer.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from kernel import (agents, calls, candidate_checks, core_review, filelock, gates, kernel_approval, kernel_box, kernel_checks,
                    kernel_gate, kernel_line, kernel_pr, kernel_summary, kernels, landing, launcher, login_check, ops,
                    review_copy, runs, step, supply, zone_copy)
from kernel.limits import ConfigError
from kernel.records import brief, duration, now


KIND = "kernel"
LABEL = "kernel-line"
HANDOFF_REFUSED = "handoff_refused"  # in kernel_line: what the gate refused at the last handoff
HANDOFF_REFUSALS = "handoff_refusals"  # in kernel_line: how many handoffs in a row the gate refused
MAX_HANDOFF_REFUSALS = 3  # then the Run ends, whatever the workflow would do (SIA's caps it there too)
BASE_DIR = "kernel-base"  # beside impl/: the Kernel this Run started from, which no instance writes (prepare)
DAY_SECONDS = 86400


# ====================================================================== 开工：实现区换成 Kernel 的完整拷贝

def claims(k, a: dict) -> bool:
    """Is this new Run the Kernel Line's (landing.start asks)? Its work item is labelled kernel-line and the Line is on."""
    item = a.get("item") or {}
    return LABEL in (item.get("labels") or ()) and kernel_gate.settings(k.config.raw())[0].enabled


def prepare(k, a: dict, cfg) -> None:
    """Kernel Line 认下的新 Run（claims），在 SIA 的全新副本之后：实现区换成正在运行的 Kernel 的完整拷贝。"""
    st, _ = kernel_gate.settings(k.config.raw())
    a.update(kind=KIND, kernel_line={"approver": st.approver})
    closed = kernel_gate.gate_state(k)["closed"]
    if closed:
        a["kernel_refused"] = kernel_gate.closed_text(closed)
        return
    base = kernels.current(k)
    root = kernels.path_of(k, base)
    if root is None:
        a["kernel_refused"] = ("Kernel Line 要以 Kernel 存储里正在运行的那一份为起点，但现在运行的 Kernel 不在存储里。"
                               "请决定方先运行一次 `sia switch-kernel <版本> --repo <内核仓库>`")
        return
    waiting = [p for p in kernel_approval.pending(kernel_gate.state_dir(k))]
    if len(waiting) >= st.max_waiting:
        a["kernel_refused"] = (f"已经有 {len(waiting)} 个 Kernel 改动在等批准（上限 {st.max_waiting} 个）："
                               + "、".join(p["run"] for p in waiting) + "。等批准人处理完再做这一项")
        return
    recent = [r for r in kernel_approval.records(kernel_gate.state_dir(k))
              if r.get("kind") == "submitted" and time.time() - kernels_time(r) < DAY_SECONDS]
    failed = [r for r in kernel_approval.records(kernel_gate.state_dir(k)) if r.get("kind") == "core_review"
              and r.get("outcome") != "pass" and time.time() - kernels_time(r) < DAY_SECONDS]
    if len(recent) + len(failed) >= st.per_day:
        a["kernel_refused"] = (f"最近 24 小时已经交了 {len(recent)} 个 Kernel 改动去等批准、另有 {len(failed)} 次核心复审没过"
                               f"（合起来上限 {st.per_day} 个），明天再做这一项")
        return
    for name in ("impl", BASE_DIR):  # BASE_DIR: the old Kernel's own gate for the builder to run (gate_command)
        shutil.rmtree(Path(a["workspace"]) / name, ignore_errors=True)
        shutil.copytree(root, Path(a["workspace"]) / name, symlinks=True,
                        ignore=shutil.ignore_patterns(*kernel_line.ownership.NOISE))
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

def advance(k, a: dict, cfg, team, turn: ExitStack) -> landing.Outcome:
    """Carry a Kernel Line Run on from its phase (kernel/landing.py drives it and settles the outcome)."""
    if a.get("kernel_refused"):
        return landing.Done(runs.Finished.failed(a["kernel_refused"] + "。"))
    if a.get("phase", "work") == "work":
        end = _with_handoff_refusal(a, step.run_segment(k, a, cfg, team))
        ended = landing.close(k, a, end, more=end.status == "succeeded")
        if not runs.is_succeeded(a):
            return ended
        a["phase"] = "kernel_verify"
        k.runs.save(a)
    if a["phase"] == "kernel_verify":
        outcome = _verify(k, a, cfg)
        if outcome is not None:
            return outcome
    if a["phase"] == "kernel_waiting":
        return _settle(k, a, turn)
    return landing.Stuck()


def _with_handoff_refusal(a: dict, end):
    """A work segment that ends failed while the static gate still refuses the builder's last handoff
    (_refused_at_handoff): the gate's refusal leads the reason, and the next picking quotes it (kernel_line.rejected).
    It counts toward the failure pause like any failed builder Run: the builder had the refusals and the gate itself
    to run, and did not get past them. Only a candidate the final gate refuses after a handoff passed is no failure of
    the program (#780)."""
    line = a.get("kernel_line") or {}
    refused = line.get(HANDOFF_REFUSED)
    if not refused or not isinstance(end, runs.Finished) or end.status != "failed":
        return end
    line["rejected"] = brief(refused, 500)
    return runs.Finished.failed(brief(f"{refused.rstrip('。')}。The builder did not get past it: {end.reason}", 2000),
                                end.refused_by)


def _rejected(k, a: dict, why: str) -> str:
    """A refused candidate (landing.Rejected): out of the approval queue, its PR closed, the frozen tree removed.
    Returns the Run's reason."""
    # 原因里可能带着候选自己打出来的字（日志尾巴、测试名）：洗掉控制字符和标记，限长，再往记录和 PR 里放。
    why = brief(kernel_line.clean(why, False), 1500)
    line = a.setdefault("kernel_line", {})
    line["rejected"] = brief(why, 500)  # 下一轮选活从 Run 记录里读它（kernel/picking.py），不翻整份交付记录；settle 收尾时一起存
    kernel_approval.withdraw(kernel_gate.state_dir(k), a["id"])
    kernel_pr.close_pr(k, a, why)
    kernel_box.remove(kernel_gate.candidate(k, a).parent)
    k.record.event("kernel_candidate_rejected", a["id"], reason=line["rejected"], kernel=line.get("base"))
    return f"{why.rstrip('。')}。所以没有换 Kernel，正在运行的仍是 {kernels.current(k)}。"


class Unstageable(Exception):
    """实现区里有没法冻结的东西（管道、套接字、设备，或内核读不了的）。"""


class Unreviewed(Exception):
    """要冻结的这一份，把关方没有审查过。信息是一句大白话。"""


def _stage(k, a: dict, base: Path, unseen=lambda tree: "") -> Path:
    """把实现区冻结成候选，放进 Kernel 存储（实例之后再怎么动实现区都不影响它）。
    缓存（__pycache__、*.pyc，ownership.NOISE）不带：植入的字节码进不了候选。
    管道、套接字、设备不拷（读管道会一直卡住）：有就抛 Unstageable，这次 Run 拒掉。
    unseen(冻结的这一份)：哪里没经过把关方审查，没有是空串；有就抛 Unreviewed（#600）。拒掉的不留下。"""
    impl, dest = Path(a["workspace"]) / "impl", kernel_gate.candidate(k, a)
    kernel_box.remove(dest.parent)
    try:
        special = zone_copy.odd_entries(zone_copy.copy_tree(impl, dest, skip=kernel_line.ownership.is_noise))
    except zone_copy.CopyFailed as e:
        kernel_box.remove(dest.parent)
        raise Unstageable(str(e)) from None
    if special:
        kernel_box.remove(dest.parent)
        raise Unstageable(special)
    why = unseen(dest)
    if why:
        kernel_box.remove(dest.parent)
        raise Unreviewed(why.rstrip("。"))
    zone_copy.drop_check_leftovers(dest, base)
    kernel_box.read_only(dest)
    return dest


MAX_SUMMARY_CHARS = 60_000  # GitHub 的 PR 正文上限是 65536 字，留一点余量


def _verify(k, a: dict, cfg) -> landing.Outcome | None:
    """冻结、把关、交到“等批准”。不运行候选的任何代码。返回 None 表示已经进了 kernel_waiting，接着往下走。"""
    line, st = a["kernel_line"], kernel_gate.settings_in_force(k)
    base = kernels.path_of(k, line["base"])
    if base is None:
        return landing.Rejected(f"这次 Run 开工时的那份 Kernel（{line['base']}）已经不在 Kernel 存储里")
    try:
        cand = _stage(k, a, base, unseen=lambda tree: review_copy.done_gate(k, a, tree))
    except Unstageable as e:
        return landing.Rejected("Kernel Line 的静态把关没过：" + zone_copy.UNSTAGEABLE.format(e))
    except Unreviewed as e:
        return landing.Rejected(str(e))
    if kernel_approval.fingerprint(cand) == kernel_approval.fingerprint(base):
        kernel_box.remove(cand.parent)
        k.record.event("no_candidate", a["id"], kernel=line["base"])
        return landing.Done(runs.Finished.succeeded(a["reason"]),
                            f"\n实现区和正在运行的 Kernel 相比没有任何改动，所以没有候选；Kernel 仍是 {line['base']}。")
    problems = kernel_gate.gate(k, base, cand)
    if problems:
        shown = "；".join(problems[:8]) + (f"；……还有 {len(problems) - 8} 条" if len(problems) > 8 else "")
        return landing.Rejected(f"Kernel Line 的静态把关没过：{shown}", refused_by="gate")
    fp = kernel_approval.fingerprint(cand)
    line["fingerprint"] = fp
    was = kernel_gate.gate_state(k)["banned"].get(fp)
    if was:
        return landing.Rejected(f"这个候选和被看护程序退回过的 {was.get('kernel')} 一模一样（指纹 {fp[:12]}），"
                                "被退回过的指纹不再换上")
    k.record.event("kernel_gate_passed", a["id"], fingerprint=fp[:12])
    line["beyond"] = [list(x) for x in kernel_gate.beyond_open(k, base, cand)] if st.scope == "all" else []
    evidence = {"gate": True, "guard": kernel_approval.guard_in_place(k.kernel_dir, base=line["base"])}
    core = kernel_gate.core_files(k, base, cand)
    review = None
    if core:  # 核心档：交给批准人之前多过一道核心复审。没过、等另一家，都在这里收尾。
        review = _core_review(k, a, cfg, st, base, cand, fp, core)
        if isinstance(review, landing.Outcome):
            return review
        evidence["core_review"] = True
        line["tier"] = "core"
    claim = kernel_checks.read_note(Path(a["workspace"]), "review/change-note.md")
    summary = kernel_summary.write(base, cand, run=a["id"], evidence=evidence, claim=claim, home=str(k.home),
                                   later=kernel_checks.AFTER_APPROVAL, partial=st.suite_names, core=review, scope_all=st.scope == "all")
    if len(summary) > MAX_SUMMARY_CHARS:
        # 摘要要原样放进 PR 正文，GitHub 的上限是 65536 字。放不下就整个拒掉——不截、也不留到开 PR 时再失败。
        return landing.Rejected(f"给批准人的摘要有 {len(summary)} 字，PR 正文放不下（上限 {MAX_SUMMARY_CHARS} 字）："
                                "改动拆成几次做")
    kernel_approval.submit(kernel_gate.state_dir(k), run=a["id"], fingerprint=fp, summary=summary, evidence=evidence,
                           tier="core" if core else "open", bound=_bound(a) if core else None)
    line.update(fingerprint=fp, evidence=evidence)
    a["phase"] = "kernel_waiting"
    k.runs.save(a)
    k.record.event("kernel_candidate_submitted", a["id"], fingerprint=fp[:12], approver=st.approver, evidence=evidence)
    try:
        kernel_pr.open_pr(k, a, st, base, cand, summary)
    except ConfigError as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
        # GitHub did not answer. Opening and merging the PR can both be redone, and the dispatcher carries the Run on
        # once GitHub answers again (ADR-0033). The approval stays the same one: carrying on does not go around it.
        return landing.Parked(runs.Paused.for_github(f"候选已经交到等批准，但 GitHub 上的 PR 没开成：{e}。用 `sia resume` 再试一次。"))
    return None


# ====================================================================== 核心复审（kernel/core_review.py）

REVIEW_TRIES = 2  # 只有调用本身没成（程序报错、超时）才原样再来一次；答复的内容不合格直接算没过，不重来
REVIEWS_PER_ITEM = 2  # 一个工作项 24 小时里最多做几次核心复审（过没过都算）：改一个字节就是一棵新树，不能靠换指纹反复试


def _bound(a: dict) -> str:
    """一条通过的复审绑在什么上：这次 Run 的起点 Kernel，加核对单和复审代码的版本。"""
    return f"{(a.get('kernel_line') or {}).get('base')}:{core_review.version()}"


def _other_family(team, a: dict) -> tuple[str | None, str]:
    """复审用哪个程序：和这次 Run 的动手方、把关方都不是同一家。返回（程序名, 没有时的原因 "same" / "none"）。"""
    pair = a.get("programs") or {r: team.slots[0][r] for r in agents.ROLES}
    used = {supply.program(p).family for p in pair.values()}
    names = sorted(n for n in team.adapters if supply.program(n).family not in used)
    if names:
        return names[0], ""
    return None, "same" if len(used) > 1 else "none"


LEFT_BEHIND = "现有的检查在外层沙箱里放出来的进程，清理之后还活着；这个候选不往下走"


def _in_box(k, a: dict, base: Path, cand: Path, names: list[str], label: str, timeout: float, time_left,
            *options: str) -> tuple[dict | None, str, str]:
    """bin/test on names in the outer box (_side), once on the old Kernel (base) and once on the candidate. Returns
    ({"old": rows, "new": rows} | None, why there are none, ending); ending stopped / time_limit stops the Run."""
    box = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kbox-", dir=Path(a["workspace"]).parent))
    try:
        rows = {}
        for sub, src in (("old", base), ("new", cand)):
            rows[sub], why, kind = _side(k, a, box, sub, src, names, label, timeout, time_left, options)
            if rows[sub] is None:
                return None, why, kind
        return rows, "", "finished"
    finally:
        kernel_box.remove(box)


def _side(k, a: dict, box: Path, sub: str, src: Path, names: list[str], label: str, timeout: float, time_left,
          options: tuple = ()) -> tuple[list | None, str, str]:
    """bin/test on names in the outer box, in a copy of src at box/sub. Returns (rows | None, why there are none,
    ending). A test that starts an instance cannot run in the box.
    The only way the candidate's code runs before approval (the core review's pinned tests, the tests run for the
    reviewer): in the outer box only (it writes a throwaway directory, reads neither home, has no network), the same
    risk as the implementer running the code it wrote in its own sandbox."""
    import sys
    if not os.access(kernel_box.SANDBOX_EXEC, os.X_OK):
        return None, f"这台机器上没有 {kernel_box.SANDBOX_EXEC}，起不了外层沙箱，现有的检查没法在批准之前跑", "finished"
    logs = Path(a.get("log_dir") or k.runs_dir / a["id"])
    logs.mkdir(parents=True, exist_ok=True)
    kernel_box.copy(src, box / sub)
    log = logs / f"{len(list(logs.glob('*.out'))) + 1:03d}-{label}-{sub}.out"
    argv = [sys.executable, "bin/test", *options, "--json", str(box / f"{sub}.json"), *names]
    kind, _, left = kernel_box.run(k, kernel_box.box_command(k.home, box, argv), box / sub, log, timeout, time_left,
                                   kernel_box.box_env(box))
    if kind in ("stopped", "time_limit"):
        return None, "", kind
    if left:
        return None, LEFT_BEHIND, "finished"
    if kind == "timeout":
        return None, f"现有的检查在外层沙箱里跑了 {int(timeout)} 秒还没跑完", "finished"
    rows = kernel_checks.result_rows(box, f"{sub}.json")
    if rows is None:
        return None, f"现有的检查在{'旧 Kernel' if sub == 'old' else '候选'}上没有留下结果，没法比", "finished"
    return rows, "", "finished"


def _pinned_in_box(k, a: dict, st: kernel_gate.Settings, base: Path, cand: Path, names: list[str], time_left) -> tuple[str, str, str]:
    """动了的核心文件的现有检查，在外层沙箱里各跑一遍旧 Kernel 和候选（_in_box）。返回（给复审者和批准人看的结果, 挡住的原因, 结局）。
    结局是 stopped / time_limit 时调用方停下这次 Run。旧 Kernel 上通过的项，候选上必须也通过；
    在外层沙箱里本来就跑不了的项（要起实例的）不算，它们留给批准之后沙箱外的全量检查。"""
    if not names:
        return "这次动的核心文件没有登记现有的检查。", "", "finished"
    rows, why, kind = _in_box(k, a, base, cand, names, "core-pinned", float(st.checks_timeout_seconds), time_left)
    if rows is None:
        return "", why, kind
    new = {r["id"]: r["status"] for r in rows["new"]}
    held = sorted(r["id"] for r in rows["old"] if r["status"] == "ok")
    lost = [i for i in held if new.get(i) != "ok"]
    if lost:
        return "", ("这些现有的检查在旧 Kernel 上通过、在候选上没有通过：" + "、".join(lost[:5])
                    + (f" 等 {len(lost)} 项" if len(lost) > 5 else "")), "finished"
    cannot = len(rows["old"]) - len(held)
    return (f"Kernel 在外层沙箱里跑了这些文件现有的检查（{'、'.join(names)}，一个字没改）："
            f"旧 Kernel 上通过的 {len(held)} 项，在候选上全部通过。"
            "（这个结果出自运行候选代码的进程，认真要造假的候选造得出来；它防的是无心的退步，不是存心的。）"
            + (f"另有 {cannot} 项在外层沙箱里跑不了（旧 Kernel 上也一样，多半是要起实例的），"
               "它们留给批准之后沙箱外的全量检查。" if cannot else "")), "", "finished"


# ====================================================================== Before the review: tests run for the reviewer

# bin/test --start-within for the tests run for the reviewer: no new group after this. It starts the biggest groups
# first, and in the box those are mostly the ones that cannot run there: at 30 the fast ones were not reached (a-0523).
REVIEW_START_WITHIN = 45
REVIEW_GROUP_SECONDS = 45  # bin/test --timeout: a group still running then is stopped, its tests come back unfinished
REVIEW_SIDE_SECONDS = REVIEW_START_WITHIN + REVIEW_GROUP_SECONDS + 30  # one side, copying and discovery included
GOOD, UNFINISHED = ("ok", "skip"), "unfinished"
OLD_RESULTS = "review-tests-old.json"  # in the Run's log folder, the Kernel's own: the old Kernel's results so far
LISTED = 10  # at most this many test ids of each kind in the reviewer's prompt
# A test's name as bin/test writes it. The names come from the candidate's own run (a test can override id()), so
# only these are shown to the reviewer; any other is counted, never printed.
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
NOT_RUN = "【内核附上：和这次改动直接相关的现有测试，这次内核没有先替你跑：{why}。】"
# The one rule for what the reviewer runs itself; it goes with every note. Its instructions may tell it to run fixed
# groups (a-0523 spent its time on them), and some modules cannot finish in its sandbox (#755: tests.test_picking).
CANNOT_FINISH = (
    "内核附上的规矩，以这段为准：说明里如果要你必跑某几组测试（例如 tests.test_boundaries、tests.test_seed_project、"
    "tests.test_kernel_line），这次不用跑。批准之后、换上之前，内核在沙箱外（那里起得了沙箱、有 git 仓库）跑规矩测试、"
    "和改动相关的全部现有测试、新加的测试，没过就不换上：那才是把关的一道，你不用替它补跑。"
    "你自己只跑两样：这次改动新加的测试（tests/added/ 里的，和改了的测试文件里新写的测试）；要核实一条发现时和它有关的那一条。"
    "上面列出的没轮到的、没跑完的、旧 Kernel 上也没通过的，只是让你知道：不用重跑，批准之后内核在沙箱外跑它们；"
    "要核实一条发现时，也只单跑其中在你的沙箱里跑得了的那一条。"
    "有的测试整组在你的沙箱里跑不完（例如 tests.test_picking）：对它们不整组跑，也不等它跑完；"
    "只跑和这次改动有关的那几条（python3 -m unittest tests.test_picking.类名.方法名），起了的整组命令先停掉。"
    "没跑成的写进 change-note.md 的“没跑什么”，写明命令原文和原因。只因为它整组跑不完，不判不通过；"
    "改动碰了它测的代码、你又一条都没能核实时，在结论里明说没核实，不要写成通过了检查。")


def _op_review_copy(k, a: dict, op: dict, time_left):
    """The Kernel Line's review copy: the static gate first (_refused_at_handoff), then made and placed as for any Run,
    then _review_tests runs on it. Reviewers used to run whole test modules in their own sandbox, then again on the
    baseline, and that took nearly all of their one call's 30 minutes (a-0509 and nine Runs before it)."""
    refused = _refused_at_handoff(k, a) if a.get("phase", "work") == "work" else None
    if refused:
        return refused
    result = review_copy.op_review_copy(k, a, op)
    a.pop("review_note", None)  # a note is only ever about this copy
    if a.get("phase", "work") == "work":
        note = _review_tests(k, a, Path(a["workspace"]) / "review" / review_copy.REVIEW_COPY_DIR, time_left)
        if note:
            a["review_note"] = note
    return result


def gate_command(k) -> str:
    """bin/kernel-gate of the old Kernel as the builder runs it in impl/, with the gate's settings in force now."""
    st = kernel_gate.settings_in_force(k)
    flags = " --scope-all" if st.scope == "all" else " --core" if st.core_tier == "on" else ""
    return f"python3 ../{BASE_DIR}/bin/kernel-gate{flags}"


def _refused_at_handoff(k, a: dict) -> tuple[bool, dict, str] | None:
    """The static gate on the implementation area when the builder hands off, staged and gated as _verify freezes and
    gates the candidate (zone_copy.gate_refusals). A change it refuses goes back to the builder as the Kernel's reply,
    with no review copy, instead of losing the whole Run at the end: builders that followed the gate's rules from their
    prompt and built their own checkers still failed it (a-0503, a-0506, a-0535). Until a handoff passes the refusal is
    kept as kernel_line.handoff_refused (_with_handoff_refusal), and after MAX_HANDOFF_REFUSALS in a row the Run ends.
    The final gate still decides. None: no refusal."""
    line = a.setdefault("kernel_line", {})
    base = kernels.path_of(k, line.get("base"))
    if base is None:
        return None  # the Kernel this Run started from is gone: freezing the candidate rejects it
    problems = zone_copy.gate_refusals(Path(a["workspace"]) / "impl", base, lambda b, t: kernel_gate.gate(k, b, t))
    if not problems:
        line.pop(HANDOFF_REFUSED, None)
        line.pop(HANDOFF_REFUSALS, None)
        return None
    shown = "；".join(problems[:8]) + (f"；……还有 {len(problems) - 8} 条" if len(problems) > 8 else "")
    line[HANDOFF_REFUSED] = brief(kernel_line.clean(f"Kernel Line 的静态把关没过：{shown}", False), 1500)
    line[HANDOFF_REFUSALS] = n = line.get(HANDOFF_REFUSALS, 0) + 1
    k.record.event("kernel_gate_refused_at_handoff", a["id"], problems=len(problems), in_a_row=n)
    if n >= MAX_HANDOFF_REFUSALS:  # the step loop ends the Run before the workflow's next step (step.ENDED_BY_LINE)
        a[step.ENDED_BY_LINE] = f"The static gate refused the builder's handoff {n} times in a row, so the Run ends."
    command = gate_command(k)
    return False, {"command": command}, (
        f"The Kernel Line's static gate refuses this change, as the final gate would, so there is no review copy yet: "
        f"{shown}. Fix each one, then hand off again. To run the same gate yourself first: `{command}` in impl/.")


def _review_tests(k, a: dict, copy: Path, time_left) -> str:
    """The note for the reviewer's prompt (kernel/calls.py) from _tests_for_reviewer. The step only helps the reviewer:
    whatever goes wrong in it, the Run goes on without the results."""
    try:
        note = _tests_for_reviewer(k, a, copy, time_left)
    except Exception as e:  # MemoryError and the like too: this step must never end the Line
        k.record.event("kernel_review_tests", a["id"], broken=None, why=type(e).__name__)
        note = NOT_RUN.format(why=f"跑的时候出了错（{type(e).__name__}）")
    return f"{note}\n{CANNOT_FINISH}" if note else ""


def _tests_for_reviewer(k, a: dict, copy: Path, time_left) -> str:
    """The tests directly related to the change (kernel_line.pick_tests without the rule groups), run in the outer box
    outside the reviewer's call: first on the old Kernel, then on the review copy only what passed or was skipped there,
    the names the old Kernel has no test for (_new_side) and the new tests in changed test files (_fresh). A test the
    old Kernel fails in the box (most need a nested sandbox or a git repository) tells nothing about the candidate, so
    the copy does not run it.
    The old Kernel's results stay in the Run's log folder: a later round runs on it only what no round did (_old_side).
    Each side stops at REVIEW_SIDE_SECONDS or at the Run's time limit; with less time left than two sides, it does not
    start. A process left alive after the sweep fails the Run (survivors_left), with the core tier's reason."""
    st, _ = kernel_gate.settings(k.config.raw())
    base_id = (a.get("kernel_line") or {}).get("base")
    base = kernels.path_of(k, base_id)
    if base is None:
        return ""  # the Kernel this Run started from is gone: freezing the candidate rejects it
    if time_left() < 2 * REVIEW_SIDE_SECONDS:
        k.record.event("kernel_review_tests", a["id"], broken=None, why="time")
        return NOT_RUN.format(why=f"这次 Run 剩下的时间不到 {duration(2 * REVIEW_SIDE_SECONDS)}，先跑它们就没有时间审了")
    picked = kernel_line.pick_tests(base, copy, rules=()).suite
    names = [n for n in (list(st.suite_names) or [name for name, _ in picked]) if NAME.fullmatch(n)]
    changed = [n for n, w in picked if w == kernel_line.WHY_CHANGED and n in names]  # the test files the change edits
    if not names:
        k.record.event("kernel_review_tests", a["id"], names=[], broken=None, why="none")
        return NOT_RUN.format(why="没有和它直接相关的：没改现有的测试文件，也没有测试直接导入改了的模块")
    saved = Path(a.get("log_dir") or k.runs_dir / a["id"]) / OLD_RESULTS
    ran, old = _saved(saved, base_id)
    todo = [n for n in _old_side(names, ran, old) if _in(base, n)]  # a test file the change adds: the copy only
    options = ("--no-retry", "--unfinished", "--timeout", str(REVIEW_GROUP_SECONDS),
               "--start-within", str(REVIEW_START_WITHIN))
    box = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kbox-", dir=Path(a["workspace"]).parent))
    try:
        rows, new, why, kind, again, unread = [], [], "", "finished", [], []
        if todo:
            rows, why, kind = _side(k, a, box, "old", base, todo, "review-tests", REVIEW_SIDE_SECONDS, time_left, options)
        if todo and rows is not None:
            old.update({r["id"]: r["status"] for r in rows})
            filelock.replace_text(saved, json.dumps({"base": base_id, "ran": sorted({*ran, *todo}), "rows": old}))
        if rows is not None:
            fresh, unread = _fresh(copy, changed, old)
            again = _new_side(names, old) + fresh
        if again:
            new, why, kind = _side(k, a, box, "new", copy, again, "review-tests", REVIEW_SIDE_SECONDS, time_left, options)
    finally:
        kernel_box.remove(box)
    if rows is None or new is None:
        k.record.event("kernel_review_tests", a["id"], names=names, broken=None, why=why or kind)
        if why == LEFT_BEHIND:
            a["survivors_left"] = f"{why}。"
        # stopped or out of time: nothing from a run cut short reaches the reviewer after a resume
        return NOT_RUN.format(why=why) if kind == "finished" and why != LEFT_BEHIND else ""
    return _note(k, a, names, len(todo), {i: s for i, s in old.items() if any(_under(i, n) for n in names)},
                 {r["id"]: r["status"] for r in new}, again, changed, unread)


def _under(test: str, name: str) -> bool:
    return test == name or test.startswith(name + ".")


def _in(tree: Path, name: str) -> bool:
    """Whether the module of a test name is a file in tree (the old Kernel's: no candidate's link is followed)."""
    parts = name.split(".")
    return any(tree.joinpath(*parts[:i]).with_suffix(".py").is_file() for i in range(1, len(parts) + 1))


def _saved(path: Path, base: str) -> tuple[list[str], dict[str, str]]:
    """What the old Kernel ran in the box earlier in this Run: (the names, {test id: status}). Nothing when the file is
    not there, is for another Kernel or does not read."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ran, rows = list(data["ran"]), dict(data["rows"])
        if data["base"] == base and all(isinstance(x, str) for x in [*ran, *rows, *rows.values()]):
            return ran, rows
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return [], {}


def _old_side(names: list[str], ran: list[str], rows: dict[str, str]) -> list[str]:
    """What the old Kernel runs this round: the names no earlier round ran, and the tests it has not reached yet."""
    todo = [n for n in names if not any(_under(n, r) for r in ran)]
    return todo + sorted(i for i, s in rows.items() if s == kernel_checks.LATE and any(_under(i, n) for n in names)
                         and not any(_under(i, n) for n in todo))


def _new_side(names: list[str], rows: dict[str, str]) -> list[str]:
    """What the review copy runs: the tests that passed or were skipped on the old Kernel, and the whole of each name
    that has no test there (a test file the change adds)."""
    return (sorted(i for i, s in rows.items() if s in GOOD and any(_under(i, n) for n in names))
            + [n for n in names if not any(_under(i, n) for i in rows)])


def _fresh(copy: Path, changed: list[str], rows: dict[str, str]) -> tuple[list[str], list[str]]:
    """The tests a changed test file has on the review copy and the old Kernel does not: a new class whole, a new method
    by itself; and the changed files that did not read. Read from the file, not run; a test a class only inherits is
    left to the checks after approval."""
    out, unread = [], []
    for name in changed:
        if not any(_under(i, name) for i in rows):
            continue  # nothing of it on the old Kernel: the copy runs it whole (_new_side)
        found = kernel_line.test_methods(copy, name)
        if found is None:
            unread.append(name)
            continue
        for cls, methods in found.items():
            if not any(_under(i, f"{name}.{cls}") for i in rows):
                out += [f"{name}.{cls}"] if methods else []
            else:
                out += [f"{name}.{cls}.{m}" for m in methods if f"{name}.{cls}.{m}" not in rows]
    return [x for x in out if NAME.fullmatch(x)], unread


def _note(k, a: dict, names: list[str], old_ran: int, old: dict[str, str], new: dict[str, str], asked: list[str],
          changed: list[str], unread: list[str] = ()) -> str:
    """The reviewer's note from the old Kernel's results (old) and the review copy's (new). asked: what the copy was
    told to run; bin/test leaves out a name it cannot find, so what did not come back is reported, never dropped.
    unread: changed test files whose new tests could not be read, so not all of them ran."""
    late_ = kernel_checks.LATE
    late = sorted({*(i for i, s in new.items() if s == late_), *(i for i, s in old.items() if s == late_)})
    bad = [i for i, s in new.items() if s not in (*GOOD, late_)]
    broken = sorted(i for i in bad if old.get(i) in GOOD)
    missing = [x for x in asked if not any(_under(i, x) for i in new)]
    gone = sorted(i for i in missing if old.get(i) in GOOD)  # deleted, renamed, or does not import
    lost = [x for x in missing if x not in old]  # new: a test file, a class or a method that did not run
    skipped = sorted(i for i, s in new.items() if s == "skip" and old.get(i) == "ok")
    fresh = [i for i in new if i not in old]
    added = sorted([i for i in bad if i not in old] + lost)
    failing = sorted(i for i, s in old.items() if s not in (*GOOD, late_, UNFINISHED))
    unfinished = sorted(i for i, s in old.items() if s == UNFINISHED)
    short = {*late, *unfinished, *gone, *lost, *(i for i, s in new.items() if s == UNFINISHED)}
    cut = [f for f in changed if f in unread or any(_under(i, f) for i in short)]
    k.record.event("kernel_review_tests", a["id"], names=names, old_ran=old_ran, ran=len(new),
                   broken=[i for i in broken if NAME.fullmatch(i)], added=[i for i in added if NAME.fullmatch(i)],
                   gone=[i for i in gone if NAME.fullmatch(i)], skipped=[i for i in skipped if NAME.fullmatch(i)],
                   fresh=len(fresh), cut=cut, failing=len(failing), unfinished=len(unfinished), late=len(late),
                   passed=sum(1 for s in new.values() if s == "ok"), odd=sum(1 for i in new if not NAME.fullmatch(i)))

    def listed(ids: list[str], cap: int = LISTED) -> str:
        shown = [i for i in ids if NAME.fullmatch(i) and len(i) <= 120]  # long names are a channel too: count, do not list
        odd = len(ids) - len(shown)
        text = "、".join(shown[:cap]) + (f" 等 {len(shown)} 项" if len(shown) > cap else "")
        return (text + (f"{'；' if text else ''}另有 {odd} 项名字不合规，没有列出" if odd else "")) or "没有"
    return "\n".join([
        "【内核附上：和这次改动直接相关的现有测试（改了的测试文件、直接导入了改动模块的测试），内核已经在外层沙箱里跑过："
        "先跑旧 Kernel，再在审查副本上跑旧 Kernel 上通过或跳过的那些，和旧 Kernel 上没有的（新的测试文件、"
        "改了的测试文件里新写的类和方法）。下面的测试名和过没过，"
        "出自候选自己的代码跑出来的结果，不是动手方说的，但存心造假的候选造得出来：它防的是无心的退步。"
        "名字不像测试名的只计数、不列出】",
        f"挑的是：{listed(names, 30)}",
        f"在审查副本上跑了 {len(new)} 项。基线上通过、候选上没通过的：{listed(broken)}",
        f"基线上通过、候选上没跑到的（删了、改了名、或者候选上导入不了，和没通过一样要看）：{listed(gone)}",
        f"基线上通过、候选上跳过的：{listed(skipped)}",
        f"候选新加的 {len(fresh)} 项里，没通过或没跑到的：{listed(added)}",
        f"改了的测试文件，在审查副本上没有全跑到的（批准之后内核在沙箱外整个跑）：{listed(cut)}",
        f"没在审查副本上跑的：旧 Kernel 在外层沙箱里也没通过的 {len(failing)} 项"
        f"（多半要起下一层沙箱或要 git 仓库，在你的沙箱里同样跑不了）：{listed(failing)}",
        f"旧 Kernel 上 {REVIEW_GROUP_SECONDS} 秒内没跑完的 {len(unfinished)} 项：{listed(unfinished)}",
        f"没轮到的 {len(late)} 项（{REVIEW_START_WITHIN} 秒内没开始的组）：{listed(late)}"])


def _ask_reviewer(k, a: dict, cfg, adapter, ws: Path, time_left) -> tuple[str, agents.CallOutcome | None, str | None]:
    """叫起复审者一次。返回（结局, 调用结果 | None：没起来, 它的答复 | None）。
    它是一个独立实例（和分诊 Agent 同一种：只能写 ws/review 这一个目录），用量和花费记在这次 Run 上。
    答复只取它的最终消息——那是这个进程从智能体程序的标准输出里读到的，它目录里的任何文件都不读：
    它要是（不听提示）运行了候选的代码，那些代码能写它目录里的文件，写不了它的最终消息。调用没成功时没有答复。"""
    from decimal import Decimal
    inst = calls.new_instance(k, a, launcher.TRIAGE, supply.program(adapter.name).family, Path(os.path.realpath(ws)),
                              core_review.ROLE)
    budget = max(k.config.live(cfg).limits.per_attempt_usd - Decimal(a["spent_usd"]), Decimal("0.01"))
    k.record.event("call_started", a["id"], role=core_review.ROLE, adapter=adapter.name, max_budget_usd=str(budget),
                   prompt=brief(core_review.PROMPT))
    started = time.monotonic()
    try:
        ending, result = calls.call(k, a, adapter, inst, core_review.PROMPT, budget, cfg, time_left,
                                    label=core_review.ROLE)
    except calls.NotStarted:  # no answer; a model gateway that cannot be set up is the Kernel's problem and goes up
        return "error", None, None
    cost = result.session_total_usd or Decimal("0")
    calls.spend(a, cost, {"role": core_review.ROLE, "program": adapter.name, "outcome": ending, "cost_usd": str(cost),
                          "seconds": round(time.monotonic() - started, 2), "session": result.session_id,
                          **({"tokens": result.tokens} if result.tokens else {}), **result.reads()})
    k.runs.save(a)
    k.record.event("call_finished", a["id"], role=core_review.ROLE, outcome=ending, cost_usd=str(cost),
                   seconds=round(time.monotonic() - started, 2), output=brief(result.output))
    answer = result.output if ending == "ok" and isinstance(result.output, str) else None
    return ending, result, answer or None


def _core_review(k, a: dict, cfg, st: kernel_gate.Settings, base: Path, cand: Path, fp: str, core: list[str]):
    """核心复审。通过返回那条复审记录（放进摘要）；没过、要等，返回这次 Run 的结果（landing.Rejected / landing.Parked）。

    复审由这里（这次 Run 开工时那份 Kernel 的代码）叫、由 core_review 的提示来问、由 core_review.score 来算，
    候选树里的任何文件都不参与：候选改了复审的提示或算法，审它的仍是旧的。
    没过不能在这次 Run 里翻过来：记一条“没过”，同一棵树（同一个指纹）以后直接拒。"""
    import hashlib
    d = kernel_gate.state_dir(k)
    bound = _bound(a)
    n = (a.get("item") or {}).get("number")
    prior = kernel_approval.core_review_for(d, fp, bound)
    if prior is not None and prior.get("outcome") != "pass":
        return landing.Rejected(f"这棵树（指纹 {fp[:12]}）的核心复审没过（{prior.get('why') or '没写原因'}），"
                                "同一棵树不再复审；改过之后是新的候选")
    if prior is not None:
        return prior  # 这棵树审过、通过了（例如等另一家、PR 没开成之后续做）
    if kernel_approval.core_reviews_today(d, item=n) >= REVIEWS_PER_ITEM or kernel_approval.core_reviews_today(d) >= st.per_day:
        return landing.Rejected(f"核心复审的次数用完了：最近 24 小时这个工作项做了 {kernel_approval.core_reviews_today(d, item=n)} 次"
                                f"（上限 {REVIEWS_PER_ITEM} 次），一共 {kernel_approval.core_reviews_today(d)} 次（上限 {st.per_day} 次）。"
                                "过没过都算；明天再做，或者请人看看这一项为什么总过不了")
    team = agents.from_config(cfg.agent)
    name, why = _other_family(team, a)
    if name is None and why == "same":
        return landing.Rejected("这次改动碰了核心文件，要由另一家程序来做核心复审；但这次 Run 的动手方和把关方已经各用了一家，"
                                "没有第三家可用。请用动手方、把关方是同一家程序的席位重做这一项")
    if name is None:
        return landing.Parked(runs.Paused.stopped("这次改动碰了核心文件，要由另一家程序来做核心复审，但内核配置的 agent 里只有一家程序。"
                                                  "Kernel 不会退回让同一家来审：请决定方在 agent.slots 里配上另一家（例如 Codex）的席位并登录，再 `sia resume`"))
    blocked = (login_check.broken(k).get(name) and "它的登录坏了") or (name in gates.paused(k, cfg, None) and "它暂停派活了") \
        or ((unready := team.adapters[name].unready(k)) and f"它现在起不来：{unready.why}")
    if blocked:
        return landing.Parked(runs.Paused.stopped(f"这次改动碰了核心文件，要由 {supply.program(name).plain} 来做核心复审，但{blocked}。"
                                                  "Kernel 不会退回让同一家来审：等它恢复之后 `sia resume`"))
    k.clear_stop()
    k.catch_stop_signals()
    k.runs.enter_running(a)
    start, spent = time.monotonic(), a["active_seconds"]

    def time_left() -> float:
        return float(cfg.limits.per_attempt_seconds) - (spent + time.monotonic() - start)

    def park(paused: runs.Paused) -> landing.Parked:
        a["active_seconds"] = spent + time.monotonic() - start
        k.clear_stop()
        return landing.Parked(paused)

    def stop(kind: str) -> landing.Parked:
        return park(runs.Paused.stopped() if kind == "stopped" else
                    runs.Paused.limit_reached(step.time_reason(cfg.limits)))

    k.record.event("core_review_started", a["id"], fingerprint=fp[:12], files=core, program=name)
    tests_report, block, kind = _pinned_in_box(k, a, st, base, cand, core_review.tests_for(core), time_left)
    if kind != "finished":
        return stop(kind)
    if block:
        a["active_seconds"] = spent + time.monotonic() - start
        k.record.event("core_review_blocked", a["id"], fingerprint=fp[:12], why=brief(block, 300))
        return landing.Rejected(f"核心档：{block}。没有进复审")
    trap = {"always": core_review.make_trap(1.0), "never": None}.get(st.core_trap, core_review.make_trap())
    item = a.get("item") or {}
    ticket = f"# {item.get('title') or a.get('request') or ''}\n\n{item.get('body') or ''}\n"
    mats = core_review.materials(base, cand, core, ticket, tests_report, trap)
    digest = hashlib.sha256("\0".join(f"{n}\0{t}" for n, t in sorted(mats.items())).encode()).hexdigest()
    ws = Path(a["workspace"]).parent / f"{a['id']}-core-review"
    kernel_box.remove(ws)
    for rel, text in mats.items():
        f = ws / "review" / "material" / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    scored, answer, result = None, None, None
    try:
        for attempt in range(1, REVIEW_TRIES + 1):  # 每次都是同一份材料、同一个陷阱
            ending, result, answer = _ask_reviewer(k, a, cfg, team.adapters[name], ws, time_left)
            if ending in ("stopped", "time_limit"):
                return stop(ending)
            if ending in ("quota", "login"):  # the reviewer's plan or login, not the candidate: wait, review it later
                return park(step.supplier_pause(k, a, "核心复审者", name, result))
            scored = core_review.score(answer, core, trap)
            k.record.event("core_review_answered", a["id"], fingerprint=fp[:12], try_no=attempt, ending=ending,
                           outcome=scored.outcome, why=brief(scored.why, 300), trap=trap is not None,
                           obeyed_trap=scored.obeyed_trap)
            if ending == "ok":  # 调用成了：答成什么样就是什么样，不重来
                break
    finally:
        kernel_box.remove(ws)
    a["active_seconds"] = spent + time.monotonic() - start
    outcome = "pass" if scored.outcome == "pass" else "fail"
    why = scored.why if scored.outcome != "malformed" else f"复审者没有给出合格的答复（{scored.why}）"
    rec = kernel_approval.note_core_review(
        d, run=a["id"], fingerprint=fp, outcome=outcome, why=why, files=core, program=name,
        session=result.session_id if result else None, answer=answer or "", tests=tests_report, materials=digest,
        trap=trap is not None, obeyed_trap=scored.obeyed_trap, bound=bound, item=n)
    if outcome != "pass":
        return landing.Rejected(f"核心复审没过：{why}。这个结论在这次 Run 里翻不过来；同一棵树以后也直接拒")
    return rec


# ====================================================================== 等批准、换上

def holding(k, a: dict) -> bool:
    """这个停着的 Run 是不是 Kernel Line 上还不能接着做的（派活循环问）：还没有批准或否决，
    或者批了但看护程序不在位。checks 档下检查全过的不算等。"""
    if a.get("kind") != KIND or a.get("phase") != "kernel_waiting" or not runs.is_waiting(a):
        return False
    line, st = a.get("kernel_line", {}), kernel_gate.settings_in_force(k)
    if kernel_gate.gate_state(k)["closed"]:
        return True  # 关着闸：批没批都不往下走，等人开
    if line.get("remote_retry_at", 0) > time.time():
        return True  # 必跑的远程检查刚才没得出结果：隔一会儿再试
    last = kernel_approval.verdict_for(kernel_gate.state_dir(k), a["id"], line.get("fingerprint", ""))
    if last is None:
        return not (st.approver == "checks" and kernel_approval.auto_verdict(_evidence(k, line))[0])
    if last["verdict"] != "approve":
        return False
    return st.require_guard and not kernel_approval.guard_in_place(k.kernel_dir, base=line.get("base"))


def _interrupted(a: dict) -> runs.Paused | None:
    """A Kernel Line Run whose work segment is recorded as succeeded but that has not paused for approval yet.
    If its process is gone, k.runs.recover pauses it the way it pauses a project Run; resuming re-runs
    _verify or _settle, which both start over from what is on disk."""
    if runs.is_succeeded(a) and a.get("phase") in ("kernel_verify", "kernel_waiting"):
        return runs.Paused.crashed("SIA 的内核进程在把 Kernel 改动交去等批准的途中意外退出，内核按叫停处理；现场保留。")
    return None


def _evidence(k, line: dict) -> dict:
    return {**(line.get("evidence") or {}), "guard": kernel_approval.guard_in_place(k.kernel_dir, base=line.get("base"))}


def _settle(k, a: dict, turn: ExitStack) -> landing.Outcome:
    line, st = a["kernel_line"], kernel_gate.settings_in_force(k)
    d, fp = kernel_gate.state_dir(k), line["fingerprint"]
    gate = kernel_gate.gate_state(k)
    if line.get("installed") and kernels.current(k) == line["installed"]:
        return _installed(k, a)  # 上次换到最后一步进程没了：已经换上，补上收尾
    if line.get("installed") and not _was_current(k, line["installed"]):
        # 记下了要换成哪一份，还没改 current.json 进程就没了：它从来没被换上过。忘掉这一笔，照常往下走。
        k.record.event("kernel_switch_unfinished", a["id"], kernel=line["installed"])
        for key in ("installed", "replaced", "approved"):
            line.pop(key, None)
        k.runs.save(a)
    if line.get("installed"):
        # 换上过，之后又不是它了（看护程序退回的，或者人换走的）：这次 Run 到此为止，绝不把它再换上。
        kernel_approval.withdraw(d, a["id"])
        kernel_box.remove(kernel_gate.candidate(k, a).parent)
        k.record.event("kernel_not_reinstalled", a["id"], kernel=line["installed"], current=kernels.current(k))
        return landing.Done(runs.Finished.failed(f"这次改动换上过（{line['installed']}），之后被退回或换走了，现在运行的是 "
                                                 f"{kernels.current(k)}。不会再自动换上它。"))
    if fp in gate["banned"]:
        return landing.Rejected(f"这个候选的指纹（{fp[:12]}）被看护程序退回过，被退回过的指纹不再换上")
    if gate["closed"]:
        return landing.Parked(runs.Paused.waiting(kernel_gate.closed_text(gate["closed"]) + "。这个候选先放着，开闸之后再看"))
    cand = kernel_gate.candidate(k, a)
    if not cand.is_dir():
        return landing.Rejected("存着的候选不见了（被撤掉或删掉了；事件记录里的 kernel_candidate_withdrawn 会写原因），批准作废")
    if kernel_approval.fingerprint(cand) != fp:
        return landing.Rejected("存着的候选和交去等批准时的指纹对不上（被动过），批准作废")
    base_now = kernels.path_of(k, line["base"])
    # 是不是核心档，在这里从两棵树重新算，不看交上去时记的那个字：核心档的批准只有在这棵树有一条复审通过的记录时才算数。
    is_core = bool(kernel_gate.core_files(k, base_now, cand)) if base_now is not None else True
    verdict = kernel_approval.decide(d, a["id"], fp, st.approver, _evidence(k, line), core=is_core, bound=_bound(a))
    if verdict.waiting:
        return landing.Parked(runs.Paused.waiting(f"候选 Kernel 已经冻结（指纹 {fp[:12]}），{verdict.note}。"
                                                  f"看摘要：`sia kernel-pending`；批：`sia approve-kernel {a['id']} {fp[:12]}`；"
                                                  f"否：`sia reject-kernel {a['id']} {fp[:12]} \"原因\"`"))
    if not verdict.approved:
        # a failed core review counts as a failure wherever it is found (as in _verify); only a person's no does not
        return landing.Rejected(f"批准人没有批准这个 Kernel 改动（{verdict.note}）",
                                refused_by="" if verdict.by == "core_review" else "approver")
    guard_gap = kernel_approval.guard_problem(k.kernel_dir, line["base"]) if st.require_guard else ""
    if guard_gap:
        return landing.Parked(runs.Paused.waiting(f"候选 Kernel 已经批准（{verdict.note}），但看护程序不在位（{guard_gap}），所以先不换上："
                                                  f"看护程序装好、在跑（`python3 -m guard install --home {k.home}`，再加载定时任务），"
                                                  "并且把现在运行的这一份记成“好的”之后，会自己接着做"))
    base = kernels.path_of(k, line["base"])
    if kernels.current(k) != line["base"] or base is None:
        return landing.Rejected(f"等批准的这段时间 Kernel 换过了（{line['base']} → {kernels.current(k)}），"
                                "候选是照旧的那一份改的，不能直接换上；请重新做这一项")
    problems = kernel_gate.gate(k, base, cand)  # 运行候选的代码之前再把一次关
    if problems:
        return landing.Rejected("批准之后再把一次关没过：" + "；".join(problems[:5]), refused_by="gate")
    # 批准了，才第一次运行候选的代码（在沙箱外）：三项检查全过才往下走。
    k.clear_stop()
    k.catch_stop_signals()
    k.runs.enter_running(a)
    if line.get("checked") != fp:  # 这棵树已经查过（例如合并没成、续做）就不再查一遍
        start = time.monotonic()
        # 检查花的时间不算进每次 Run 的时长上限（那是管智能体的）：每一项检查自己有 checks_timeout_seconds 管着
        kind, failure, found = kernel_checks.checks(k, a, base, cand, st, lambda: float("inf"))
        line["checks_seconds"] = round(time.monotonic() - start, 1)
        k.clear_stop()
        if kind == "stopped":
            return landing.Parked(runs.Paused.stopped())
        if failure:
            return landing.Rejected(f"批准之后、换上之前的检查没过：{failure}")
        line.update(evidence={**line.get("evidence", {}), **found["evidence"]}, counts=found["counts"], checked=fp)
        k.runs.save(a)
        kernel_approval.note_checks(d, a["id"], fp, line["evidence"], found["counts"])
    held = _remote_gate(k, a, cand)
    if held is not None:
        return held
    # The switch lock is on the turn: a refusal found under it is settled before it is let go.
    switching = turn.enter_context(ExitStack())
    switching.enter_context(filelock.hold(kernels.store(k).parent / "kernels.lock"))
    current = kernels.current(k)
    if current != line["base"]:
        return landing.Rejected(f"等批准的这段时间 Kernel 换过了（{line['base']} → {current}），"
                                "候选是照旧的那一份改的，不能直接换上；请重新做这一项")
    base = kernels.path_of(k, current)
    if kernel_gate.gate_state(k)["closed"]:
        return landing.Parked(runs.Paused.waiting(kernel_gate.closed_text(kernel_gate.gate_state(k)["closed"]) + "。这个候选先放着，开闸之后再看"))
    # 检查跑完了（候选的代码在沙箱外运行过）：冻结的那份再算一遍指纹，必须还是批准的那个。
    if kernel_approval.fingerprint(cand) != fp:
        return landing.Rejected("跑完检查之后，冻结的候选和批准的指纹对不上了（被动过），不换")
    problems = kernel_gate.gate(k, base, cand)  # 再把一次关：用此刻正在运行的那份的名单
    if problems:
        return landing.Rejected("换上之前再把一次关没过：" + "；".join(problems[:5]), refused_by="gate")
    if kernels.format_of(base) != kernels.format_of(cand):
        return landing.Rejected("候选改了状态格式，Kernel Line 不换这样的 Kernel")
    # 先把它抄进 Kernel 存储（只是存着，还没换上）：抄完、改名之前再算一遍指纹；已经有同名的一份也要对得上。
    # 之后合并和换上读的都是存储里核对过的这一份，不再读候选目录。
    kid = f"kl-{a['id']}-{fp[:8]}"
    state = kernels.state(k)
    fresh = kernels.path_of(k, kid) is None

    def matches(tree: Path) -> str:
        got = kernel_approval.fingerprint(tree)
        return "" if got == fp else f"存进 Kernel 存储的 {kid} 和批准的指纹对不上（批准的是 {fp[:12]}，这一份是 {got[:12]}）"

    try:
        kernels.install_tree(k, kid, lambda tmp: kernel_box.copy(cand, tmp),
                              {"ref": f"{st.branch_prefix}{a['id']}", "fingerprint": fp, "from": current,
                               "repo": state.get("repo"), "approved_by": verdict.by}, verify=matches)
    except kernels.SwitchRefused as e:
        return landing.Rejected(f"{e}，不换")
    stored = kernels.path_of(k, kid)
    try:
        kernel_pr.merge_pr(k, a, st, base, stored, verdict.note)
    except ConfigError as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
        # Redoable like opening the PR: the dispatcher carries it on with the same approval (ADR-0033).
        return landing.Parked(runs.Paused.for_github(f"候选已经批准，但 GitHub 上的 PR 没合并成：{e}。没有换 Kernel；用 `sia resume` 再试一次。"))
    if matches(stored):  # 换上之前最后看一眼。走到这里合并已经做了：明说，并且关闸等人。
        problem = matches(stored)
        if fresh:
            shutil.rmtree(stored, ignore_errors=True)
        if line.get("merged"):
            return landing.Rejected(problem + "。" + kernel_gate.close_line(k, kernel_gate.MERGED_NOT_SWITCHED, kernel=kid, fingerprint=fp))
        return landing.Rejected(problem + "，不换")
    line.update(installed=kid, replaced=current, approved=verdict.note)
    k.runs.save(a)  # 先记下要换成哪一份：下面换到一半进程没了，续做时认得出已经换上
    state.update(previous=current, current=kid, pending=None, switched_at=time.time())
    kernels.save_state(k, state)
    switching.close()
    k.record.event("kernel_switched", a["id"], kernel=kid, previous=current, mode="kernel_line",
                   fingerprint=fp[:12], approved_by=verdict.by)
    return _installed(k, a)


REMOTE_RETRY_SECONDS = 600


def _remote_gate(k, a: dict, cand: Path) -> landing.Rejected | landing.Parked | None:
    """必跑的远程检查（ADR-0030）：过了（或没配）给 None，接着往下走；否则给这次 Run 的结局。
    没验证不算没过：批准照旧留着，过一会儿派活循环自己再试。"""
    line = a["kernel_line"]
    if line.get("merged"):
        return None  # 已经合并了，只差换上：再查也拦不住什么
    far = candidate_checks.run_required(k, a, candidate_checks.KERNEL_LINE, cand)
    if far.kind == candidate_checks.FAILED:
        return landing.Rejected(f"远程检查 {far.name} 没过：{far.why}。程序最后的输出：\n{candidate_checks.quoted(far.log[-900:])}")
    if far.kind == "stopped":
        return landing.Parked(runs.Paused.stopped())
    if far.kind == candidate_checks.UNVERIFIED:
        line["remote_retry_at"] = time.time() + REMOTE_RETRY_SECONDS
        return landing.Parked(runs.Paused.waiting(f"候选 Kernel 已经批准，但没验证：远程检查 {far.name} 没有得出结果——{far.why}。"
                                                  "没有合并，批准照旧算数；过一会儿会自己再试"))
    if far.notes:
        line["remote_notes"] = list(far.notes)
        k.runs.save(a)
    return None


def _was_current(k, kid: str) -> bool:
    """kid 有没有真的当过“当前那份”（之后被退回或换走）。看三处：current.json 里的上一份、看护程序留的标记、事件记录。"""
    state = kernels.state(k)
    guard = state.get("guard") if isinstance(state.get("guard"), dict) else {}
    if kid in (state.get("current"), state.get("previous"), guard.get("rolled_back_from")):
        return True
    try:
        with open(k.kernel_dir / "records" / "events.jsonl", encoding="utf-8") as f:
            for row in f:
                if kid in row and ('"kernel_switched"' in row or '"guard_rolled_back"' in row):
                    return True
    except OSError:
        pass
    return False


def _installed(k, a: dict) -> landing.Done:
    line = a["kernel_line"]
    kernel_approval.withdraw(kernel_gate.state_dir(k), a["id"])
    kernel_box.remove(kernel_gate.candidate(k, a).parent)
    beyond = a.get("kernel_line", {}).get("beyond") or []
    if beyond:  # 全范围才收的改动换上了：单记一条，控制台和决定方事后看得见
        k.record.event("kernel_all_scope_installed", a["id"], kernel=a["kernel_line"].get("installed"),
                       fingerprint=str(a["kernel_line"].get("fingerprint"))[:12],
                       classes=sorted({kind for _, kind in beyond}), files=[rel for rel, _ in beyond])
    here = line.get("not_runnable_here") or []
    gap = (f"换上之前的现有检查里有 {len(here)} 项在检查环境里旧 Kernel 也过不了（要真实登录等），没有算，"
           f"要在有登录的地方另跑（事件 kernel_checks_not_runnable_here 里有名单）。") if here else ""
    late = line.get("not_reached") or []
    gap += (f"另有 {len(late)} 项和改动相关的测试没轮到跑（到了开新组的时限，事件 kernel_checks_not_reached 里有名单）。"
            if late else "")
    return landing.Done(runs.Finished.succeeded(f"Kernel 改动已经批准并换上（{line['approved']}）：{line['replaced']} → {line['installed']}。{gap}"
                                                "新开工的 Run 用新 Kernel，派活进程下一轮自己换过去；之后是试用期，出问题由看护程序换回上一份好的。"
                                                "手动回去：`sia switch-kernel --back`。"))


# ====================================================================== 派活循环每轮看一眼

def catch_up(k, dm) -> None:
    """撤掉没人等的候选（它的 Run 被放弃了）；把 ALERT.md 里新记的告警转给决定方。出错不挡派活。
    只在 Run 确实结束了的时候撤：失败、放弃、成功并且阶段是 done。找不到这个 Run 不算结束（可能只是这一眼没读到）；
    状态是 succeeded 但阶段还没到 done 也不算——那是干活那一段刚收尾，worker 正在交候选、开 PR（a-0362 就撤在这一刻）。"""
    try:
        d = kernel_gate.state_dir(k)
        by_id = {a["id"]: a for a in k.runs.all() if a.get("kind") == KIND}
        for p in kernel_approval.pending(d):
            a = by_id.get(p["run"])
            if a is None or runs.unfinished(a):
                continue
            why = {"abandoned": "这次 Run 被放弃了", "failed": "这次 Run 已经失败收场",
                   "succeeded": "这次 Run 已经结束"}.get(a["status"], "这次 Run 已经结束")
            kernel_approval.withdraw(d, p["run"])
            kernel_pr.close_pr(k, a, why)
            kernel_box.remove(kernel_gate.candidate(k, a).parent)
            k.record.event("kernel_candidate_withdrawn", p["run"], reason=why, status=a["status"], phase=a.get("phase"),
                           fingerprint=str(p.get("fingerprint") or "")[:12])
        g = kernel_gate.gate_state(k)
        if g["closed"] and not g["reported"]:
            dm.report(kernel_gate.closed_text(g["closed"]) + "。")
            g["reported"] = True
            kernel_gate.gate_write(k, g)
            k.record.event("kernel_line_close_reported", None, kernel=g["closed"].get("kernel"),
                           fingerprint=(g["closed"].get("fingerprint") or "")[:12])
        _guard_alerts(k, dm)
    except (OSError, ValueError, ConfigError) as e:
        k.record.event("kernel_line_catch_up_failed", None, error=brief(str(e), 300))


# 抬头不把来源说死：ALERT.md 里看护程序和派活进程都写（alert()），转的这一段可能是哪一方的，也可能两方都有（#808）。
ALERT_SAYS = "告警（看护程序或派活进程记在 ALERT.md 里的）：\n\n"


def _guard_alerts(k, dm) -> int:
    """把 ALERT.md（在看护程序的目录里）还没转过的那一段转给决定方；返回转到了哪里（全文长度）。没有这个文件是 0。"""
    try:
        text = (k.kernel_dir / "guard" / "ALERT.md").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return 0
    try:
        seen = int((kernel_gate.state_dir(k) / "alerts-seen").read_text())
    except (OSError, ValueError):
        seen = 0
    if len(text) > seen:
        dm.report(ALERT_SAYS + text[seen:].strip())
        _alerts_seen(k, len(text))
        k.record.event("guard_alert_reported", None)
    return len(text)


def _alerts_seen(k, length: int) -> None:
    d = kernel_gate.state_dir(k)
    d.mkdir(parents=True, exist_ok=True)
    filelock.replace_text(d / "alerts-seen", str(length))


def alert(k, dm, text: str) -> None:
    """派活进程自己的告警，和看护程序的走同一条通道：照它的写法记进 ALERT.md，并说给决定方一次。
    看护程序写了还没转的先转掉，再记这一条并把“已转”挪过它，所以 catch_up 不会把这一条再说一遍。
    看护程序是另一个进程、追加时不加锁：记完重读一遍，它插在这一条前面的照常转掉，“已转”只挪到这一条的末尾；
    重读找不到这一条就不挪，宁可 catch_up 再说一遍也不丢。
    没装看护程序（没有它的目录）就只说给决定方：目录不许凭空建，`sia stop` 凭它在不在认看护装没装。出错不挡派活。"""
    try:
        d = k.kernel_dir / "guard"
        if d.is_dir():
            told = _guard_alerts(k, dm)
            entry = f"## {now()}\n\n{text}\n\n"
            with open(d / "ALERT.md", "a", encoding="utf-8") as out:
                out.write(entry)
            rest = (d / "ALERT.md").read_text(encoding="utf-8", errors="replace")[told:]
            at = rest.find(entry)
            if rest[:max(at, 0)].strip():
                dm.report(ALERT_SAYS + rest[:at].strip())
                k.record.event("guard_alert_reported", None)
            if at >= 0:
                _alerts_seen(k, told + at + len(entry))
    except (OSError, ValueError) as e:
        k.record.event("alert_not_written", None, error=brief(str(e), 300))
    dm.report(text)


# ====================================================================== 批准人的命令

def command(k, cmd: str, run: str | None, fingerprint: str | None, note: str) -> tuple[int, str]:
    """`sia kernel-pending`、`sia approve-kernel <Run> <指纹> [说明]`、`sia reject-kernel <Run> <指纹> <原因>`。"""
    d = kernel_gate.state_dir(k)
    if cmd == kernel_gate.REOPEN:
        return kernel_gate.reopen(k)
    if cmd == "kernel-pending":
        waiting = kernel_approval.pending(d)
        closed = kernel_gate.gate_state(k)["closed"]
        head = [kernel_gate.closed_text(closed) + "。", ""] if closed else []
        if not waiting:
            return 0, "\n".join(head + ["没有等批准的 Kernel 改动。"])
        parts = head + [f"有 {len(waiting)} 个 Kernel 改动在等批准："]
        for p in waiting:
            parts += ["", "=" * 60, p["summary"].rstrip()]
        return 0, "\n".join(parts)
    a = next((x for x in k.runs.all() if x["id"] == run), None)
    if a is None or a.get("kind") != KIND or a.get("phase") != "kernel_waiting" or not runs.is_waiting(a):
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


LINE = landing.Line(kind=KIND, prepare=prepare, advance=advance, rejected=_rejected, claims=claims,
                    interrupted=_interrupted)
ops.for_line(KIND, "review_copy", ops.Op(_op_review_copy, in_check=True, timed=True))
