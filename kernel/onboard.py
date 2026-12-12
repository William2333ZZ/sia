"""`sia project onboard`：把一个项目接上 SIA，一条命令做完以前人手做的那些事（ADR-0025、0027、0030）。

What it does, in this order. Each step first looks at how things are and leaves alone what is already so: run again,
it changes nothing and says so. --dry-run stops after looking and says what it would do.

1. The project's repo answers and is private (the Kernel pushes branches and PRs there, and on an own queue writes on
   its Orders); the target branch is there, or the repo is empty and the first Order makes it.
2. On a local queue (github.kind "local"), a directory given as the project: its HEAD becomes the target branch of
   the Kernel's local repo for the project, only while that branch does not exist.
3. A Line given as a package directory is installed (as `sia line install` does); one given by name must be installed.
4. The registration (repo, branch, check, queue, Line) and the project's seats: one write of the Kernel config through
   k.config.rewrite(), refused unless the whole result still checks (registry; config.check when seats change).
5. Orders filed in SIA's queue on GitHub point at the project with the label project:<name>, so SIA's repo gets that
   label. An own queue needs none: the Kernel makes the labels it uses when it first uses them (ADR-0027).

Nothing here deletes. The changes no SIA command takes back (a label in SIA's repo, a branch pushed into the local
repo, a first registration) say so in the plan --dry-run prints and in the report.
"""

from __future__ import annotations

import json
import re
import shlex
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from kernel import config, desks, line_packages, project_tree, projects
from kernel.limits import ConfigError
from kernel.records import brief


class Refused(Exception):
    """Onboarding can't go on; the message says why in plain words."""


@dataclass(frozen=True)
class Step:
    """One line of the report: something that holds once onboarding is done."""
    text: str
    change: bool = False  # this run makes it so (a dry run: would)
    undo: str = ""        # how to take the change back


@dataclass
class Plan:
    """What onboarding found and what it will change. Built by looking only; _apply does the changes."""
    p: project_tree.Project            # the registration as it will be
    old_entry: dict | None         # the project's config entry as it was (None: not registered yet)
    entry: dict                    # ... and as it will be written
    old_slots: list | None = None  # agent.slots as they were, when they change
    slots: list | None = None      # ... and as they will be written
    package: Path | None = None    # a Line package directory to install
    seed: Path | None = None       # a directory whose HEAD becomes the target branch of the local repo
    seed_commit: str = ""          # ... the commit that HEAD was when looked at
    label: str = ""                # a label to make in SIA's repo
    steps: list[Step] = field(default_factory=list)
    first_order: list[str] = field(default_factory=list)

    @property
    def changes(self) -> bool:
        return any(s.change for s in self.steps)


def command(k, target: str | None, name: str | None = None, check: str | None = None, branch: str | None = None,
            queue: str | None = None, seats: int | None = None, line: str | None = None,
            dry_run: bool = False) -> tuple[int, str]:
    """`sia project onboard <所有者/仓库 或 目录> [--name] [--check] [--branch] [--queue] [--seats] [--line] [--dry-run]`。"""
    from kernel.runs import EXIT_FAILED, EXIT_OK, EXIT_REFUSED
    try:
        plan = _plan(k, target or "", name, check, branch, queue, seats, line)
    except Refused as e:
        return EXIT_REFUSED, f"没有接：{e}。什么都没改。"
    if dry_run or not plan.changes:
        return EXIT_OK, _report(plan, dry_run)
    try:
        _apply(k, plan)
    except (Refused, config.Unchanged, ConfigError, OSError) as e:
        return EXIT_FAILED, (f"没接完：{brief(str(e), 400).rstrip('。')}。做成了的留着；再运行一次同一条命令接着做，"
                             "做过的不会重做。")
    return EXIT_OK, _report(plan, dry_run)


# ====================================================================== look

def _plan(k, target: str, name, check, branch, queue, seats, line) -> Plan:
    raw = k.config.raw()
    reg, problem = projects.registry(raw)
    if problem:
        raise Refused(f"内核配置里的 projects 写错了：{problem}")
    local = (raw.get("github") or {}).get("kind") == "local"
    seed = None
    if projects.REPO_RE.fullmatch(target):
        repo = target
    elif target and Path(target).is_dir():
        if not local:
            raise Refused("这个 SIA 的单在 GitHub 上：请写项目在 GitHub 上的 所有者/仓库，不写本机目录")
        seed = Path(target).resolve()
        repo = f"local/{name or _slug(seed.name)}"  # a local repo's name is only a label: it follows the project
    else:
        raise Refused(f"{brief(target, 80) or '（没写）'} 既不是 所有者/仓库，也不是一个目录")
    before = _registered(reg, repo, name, branch)
    name = name or (before.name if before else _slug(repo.split("/", 1)[1]))
    if before is None and name in reg:
        raise Refused(f"项目名 {name} 已经登记成 {reg[name].repo} 的了：带 --name 另起一个")
    # Only what this run says is written: keys it doesn't name stay as they are, so a rerun rewrites nothing.
    old = dict(raw["projects"][name]) if before else None
    entry = dict(old) if old else {"repo": repo, "branch": "main"}
    if branch:
        entry["branch"] = branch
    if check:
        try:
            entry["check"] = shlex.split(check)
        except ValueError as e:
            raise Refused(f"检查命令写得不对（{e}）") from None
    if not entry.get("check"):
        raise Refused("第一次接这个项目要写检查命令：--check \"<命令>\"（内核只跑这一条，过了才合并）")
    if queue and (queue == "own" or "queue" in entry):
        entry["queue"] = queue
    install, entry_line = _line(k, name, line)
    if entry_line:
        entry["line"] = entry_line
    candidate = {**raw, "projects": {**(raw.get("projects") or {}), name: entry}}
    found, problem = projects.registry(candidate)
    if problem:
        raise Refused(problem)
    plan = Plan(found[name], old, entry, seed=seed, package=install[0] if install else None)
    reach, refs = _reach(k, plan)
    seats_step = _seats(k, raw, candidate, plan, seats)
    label = [] if local or plan.p.own_queue else [_label(k, plan)]
    plan.steps = [reach, *_seed_step(k, plan, refs), *install[1:], _register(plan, before),
                  _queue(plan, before), _line_step(k, plan), seats_step, *label]
    plan.first_order = _first_order(raw, plan.p, local, plan.p.line or projects.line_of(k, None),
                                    plan.package is not None)
    return plan


def _slug(text: str) -> str:
    """A project name made from a repo or directory name: lower case, letters, digits and hyphens, at most 40."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].rstrip("-")


def _registered(reg: dict, repo: str, name: str | None, branch: str | None):
    """The registration this run is about, if there is one: the name given, else the one registered for this repo."""
    if name:
        p = reg.get(name)
        if p and p.repo.lower() != repo.lower():
            raise Refused(f"项目名 {name} 已经登记成 {p.repo} 的了：换一个 --name")
        return p
    same = [p for p in reg.values() if p.repo.lower() == repo.lower() and branch in (None, p.branch)]
    if len(same) > 1:
        raise Refused(f"{repo} 登记了不止一个项目（{'、'.join(p.name for p in same)}）：带 --name 说是哪一个")
    return same[0] if same else None


def _reach(k, plan: Plan) -> tuple[Step, dict]:
    """The repo answers and is private, and its branch is there unless it is empty or about to be seeded. Its refs."""
    p = plan.p
    gh = project_tree.channel(k, p)
    try:
        remote = gh.look_remote()  # looking makes nothing: a fake or local repo not made yet is empty
        refs = project_tree.remote_refs(*remote) if remote else {}
        private = gh.visibility()["private"]
    except (ConfigError, OSError, KeyError, ValueError) as e:
        raise Refused(f"连不上 {p.repo}（{brief(str(e), 200)}）") from None
    if not private:
        raise Refused(f"{p.repo} 是公开仓库：内核往那里推分支、开 PR，PR 里写着改动说明和审查结论，在公开仓库里就是对外发布。"
                      "先把仓库设成私有")
    if p.own_queue and (plan.old_entry or {}).get("queue") != "own":
        if why := projects.own_queue_problem(k, p):
            raise Refused(why.rstrip("。"))
    if plan.seed is None and (problem := project_tree.missing_branch(p, set(refs))):
        raise Refused(f"{p.repo} 的{problem}：分支名写错了的话，带 --branch 再运行")
    return Step(f"{p.repo} 连得上，是私有仓库"
                + ("" if refs or plan.seed else f"；现在是空的，第一张单做完时内核建出 {p.branch} 分支")), refs


def _seed_step(k, plan: Plan, refs: dict) -> list[Step]:
    """A local queue's project given as a directory: its HEAD becomes the target branch, while that branch is not there."""
    if plan.seed is None:
        return []
    p, src = plan.p, plan.seed
    try:
        mine = project_tree.remote_refs(str(src)).get("HEAD")
    except ConfigError as e:
        raise Refused(f"{src} 读不出提交（{brief(str(e), 200)}）") from None
    if mine is None:
        raise Refused(f"{src} 里还没有提交，没有东西可以推进项目的仓库")
    there = refs.get(f"refs/heads/{p.branch}")
    if there is None:
        if problem := project_tree.missing_branch(p, set(refs)):
            raise Refused(f"{p.repo} 的{problem}：分支名写错了的话，带 --branch 再运行")
        plan.seed_commit = mine
        return [Step(f"项目的本机仓库有 {p.branch} 分支，是 {src} 的 HEAD（{mine[:12]}）", True,
                     f"SIA 撤不了：要撤销，人手删掉本机仓库里的 {p.branch} 分支（仓库在哪，`sia project list` 写着）")]
    if there != mine and not project_tree.shares_history(k, p, src, mine, there):
        raise Refused(f"{p.repo} 已经登记成项目 {p.name}，可 {src} 和它的仓库没有共同的历史，看着是另一个项目："
                      "带 --name 给它另起一个名字")
    plan.seed = None
    if there == mine:
        return [Step(f"项目的本机仓库有 {p.branch} 分支，是 {src} 的 HEAD（{mine[:12]}）")]
    return [Step(f"项目的本机仓库的 {p.branch} 分支已经有提交（{there[:12]}），不是 {src} 的 HEAD；没有拿它去盖")]


def _line(k, name: str, line: str | None) -> tuple[tuple, str | None]:
    """--line: a package directory (installed if this copy isn't the one in use) or the name of an installed Line.
    Returns ((package dir, its Step) or (), the Line to write into the registration or None to leave it)."""
    if line is None:
        return (), None
    src = Path(line)
    if not (src / "line").is_dir():
        if line_packages.NAME_RE.fullmatch(line) and line_packages.line_current(k, line) is not None:
            return (), line
        raise Refused(f"没装过叫 {brief(line, 40)} 的 Line，{brief(line, 80)} 也不是一个带 line/ 的目录")
    with tempfile.TemporaryDirectory(prefix="sia-onboard-line-") as tmp:
        try:
            lname, digest = line_packages.read_package(line, Path(tmp))
        except config.Unchanged as e:
            raise Refused(f"Line 包装不上：{e}") from None
    current, (n, there) = line_packages.line_current(k, lname), line_packages.line_copy(k, lname, digest)
    if there and n == current:
        return (), lname
    # Every project whose Runs resolve to this Line starts on this copy: by its own registration or by the home's
    # default, and whether it runs on another copy now or waits because the Line isn't installed.
    others = "、".join(x for x in projects.line_users(k).get(lname, []) if x != name)
    if current:
        also = f"；{others} 也走这条 Line，它们之后开工的 Run 也换成这一份" if others else ""
        undo = f"撤销：之前用第 {current} 份，`sia line back {lname}` 一次退一份，`sia line list` 看有哪几份"
    else:
        also = f"；{others} 也走这条 Line，现在因为它没装而不派，装上以后它们的单也开始派、走这一份" if others else ""
        undo = (f"SIA 撤不了：没有卸下 Line 的命令，装上以后 {others} 的单就会派" if others else
                "撤销：不用它就是了，装上的这一份留在内核存储里")
    step = Step(f"Line {lname} 用第 {n} 份（{src} 里的这一份）{also}", True, undo)
    return (src, step), lname


def _register(plan: Plan, before) -> Step:
    p = plan.p
    changed = before is None or (before.branch, before.check) != (p.branch, p.check)
    undo = (f"撤销：SIA 还没有删除登记的命令，要人手从内核配置的 projects 里删掉 {p.name}" if before is None else
            f"撤销：照原来的再登记一次 `sia project add {p.name} {before.repo} --branch {before.branch} "
            f"--check {shlex.quote(before.check_text)}`")
    return Step(f"登记：{p.repo} 的 {p.branch} 分支，检查命令 `{p.check_text}`", changed, undo)


def _queue(plan: Plan, before) -> Step:
    p, was_own = plan.p, bool(before and before.own_queue)
    if p.own_queue:
        return Step(f"单提在 {p.repo} 自己的 issue 里", not was_own, f"撤销：`sia project queue {p.name} sia`")
    return Step(f"单提在 SIA 的队列里，用标签 {projects.LABEL_PREFIX}{p.name} 指过去", was_own,
                f"撤销：`sia project queue {p.name} own`")


def _line_step(k, plan: Plan) -> Step:
    was, now = (plan.old_entry or {}).get("line"), plan.entry.get("line")
    if now:
        return Step(f"它的单走 Line {now}", now != was,
                    f"撤销：`sia project line {plan.p.name}" + (f" {was}`" if was else "`"))
    default = projects.line_of(k, None)
    return Step(f"它的单走主目录默认的 Line {default}" if default else "它的单走 SIA 自带的 Line")


def _seats(k, raw: dict, candidate: dict, plan: Plan, want: int | None) -> Step:
    """--seats N: exactly N of agent.slots are the project's own, taken from the common pool's last ones (one stays
    SIA's) or handed back from its own last ones."""
    name, slots = plan.p.name, (raw.get("agent") or {}).get("slots")
    mine = [i for i, s in enumerate(slots) if isinstance(s, dict) and s.get("agency") == name] \
        if isinstance(slots, list) else []
    pool_text = "席位：没有只给它的，和 SIA 一起用公用池"
    if want is not None and want < 0:
        raise Refused("--seats 要写 0 或更大的数")
    if want is None or want == len(mine):
        return Step(f"席位：{len(mine)} 个只给它用" if mine else pool_text)
    if not isinstance(slots, list) or not all(isinstance(s, dict) for s in slots):
        raise Refused("内核配置的 agent 没有按工位写（agent.slots），没有席位可分")
    new = [dict(s) for s in slots]
    pool = [i for i, s in enumerate(new) if s.get("agency", desks.SIA) == desks.SIA]
    need = want - len(mine)
    if need > len(pool) - 1:
        raise Refused(f"公用池现在 {len(pool)} 个席位，至少留一个给 SIA，分不出 {need} 个")
    for i in pool[len(pool) - need:] if need > 0 else ():
        new[i]["agency"] = name
    for i in mine[want:]:
        del new[i]["agency"]
    _check_whole(k, {**candidate, "agent": {**raw["agent"], "slots": new}})
    plan.old_slots, plan.slots = slots, new
    return Step(f"席位：{want} 个只给它用" if want else pool_text, True, f"撤销：带 --seats {len(mine)} 再运行一次")


def _check_whole(k, raw: dict) -> None:
    """The dispatcher would take the Kernel config `raw` (config.check), else Refused."""
    with tempfile.TemporaryDirectory(prefix="sia-onboard-") as tmp:
        f = Path(tmp) / "config.json"
        f.write_text(json.dumps(raw, ensure_ascii=False))
        try:
            config.check(f)
        except ConfigError as e:
            raise Refused(str(e).removeprefix("SIA 没有启动：").replace(str(f), str(k.config.real)).rstrip("。")) from None


def _label(k, plan: Plan) -> Step:
    label = f"{projects.LABEL_PREFIX}{plan.p.name}"
    try:
        have = label in desks.sia(k).gh.labels()
    except ConfigError as e:
        raise Refused(f"看不了 SIA 仓库里有哪些标签（{brief(str(e), 200)}）") from None
    plan.label = "" if have else label
    return Step(f"SIA 的仓库有标签 {label}（开单时加上它，单就归 {plan.p.name}）", not have,
                "SIA 撤不了：要删，到仓库的标签页人手删")


def _first_order(raw: dict, p: project_tree.Project, local: bool, line: str | None, new_package: bool) -> list[str]:
    if local:
        how = f"`sia order add --project {p.name} --title \"<标题>\" --body-file <正文.md>`，再 `sia approve <它给的编号>`"
    elif p.own_queue:
        how = f"在 {p.repo} 开一个 issue，再 `sia approve {p.name}#<编号>`"
    else:
        sia_repo = (raw.get("github") or {}).get("repo")
        how = (f"在 {sia_repo} 开" if sia_repo else "在 SIA 的仓库开") \
            + f"一个 issue，加标签 {projects.LABEL_PREFIX}{p.name}，再 `sia approve <编号>`"
    return ["第一张单：",
            f"- 怎么开：{how}。",
            "- 一张单只做一件事（一个页面或一个功能）。正文写：做哪一件、它在源码里的位置；参考材料的绝对路径和提交号；"
            "验收条件，一条一条写看得见的结果；不做什么。动手方和把关方只看得到批准时锁定的正文。",
            f"- 内核在沙箱里跑检查命令 `{p.check_text}`，退出码是 0 才合并进 {p.repo} 的 {p.branch}"
            + (f"；这张单走 Line {line}。" if line else "。"),
            *(["- Line 包写得对不对，SIA 到 Run 开工读包时才查；想在第一张单之前查，"
               "照 docs/build-your-own-line.md 第 7 节跑一次加载代码。"] if new_package else [])]


# ====================================================================== do

def _apply(k, plan: Plan) -> None:
    """The changes. Nothing shared moves unless the onboard goes through: under the config's lock, once it is clear
    nobody changed the config meanwhile, the project's repo is seeded and the Line installed, then the config is
    written; a Line installed for a config that could not be written is put back on the copy it was on.
    A label in SIA's repo, which SIA can't take back, comes last."""
    p, finished, written, installed = plan.p, False, False, None
    try:
        with k.config.rewrite() as raw:
            now = (raw.get("projects") or {}).get(p.name)
            if now != plan.old_entry or (plan.slots is not None and raw["agent"].get("slots") != plan.old_slots):
                raise config.Unchanged("内核配置在这期间被别人改过了")
            raw["projects"] = {**(raw.get("projects") or {}), p.name: plan.entry}
            if plan.slots is not None:
                raw["agent"]["slots"] = plan.slots
            if problem := projects.registry(raw)[1]:
                raise config.Unchanged(problem)
            if plan.seed is not None:
                project_tree.seed_branch(k, p, plan.seed, plan.seed_commit)
            if plan.package is not None:
                line = plan.entry["line"]
                was = line_packages.line_current(k, line)
                ok, text = line_packages.install_line(k, str(plan.package))
                if not ok:
                    raise config.Unchanged(text)
                installed = (line, was)
        written = True
        if plan.label:
            desks.sia(k).gh.create_label(plan.label)
        finished = True
    except Exception:
        if installed and not written:
            line_packages.line_restore(k, *installed)
        raise
    finally:
        k.record.event("project_onboarded", None, project=p.name, repo=p.repo, finished=finished,
                       steps=[s.text for s in plan.steps if s.change])


def _report(plan: Plan, dry_run: bool) -> str:
    p = plan.p
    out = [f"项目 {p.name}（{p.repo} 的 {p.branch} 分支）" + ("，只看不改（--dry-run）：" if dry_run else "：")]
    for s in plan.steps:
        mark = ("会做：" if dry_run else "做了：") if s.change else "已经是："
        out.append(f"- {mark}{s.text}" + (f"。{s.undo}" if s.change and s.undo else ""))
    if not plan.changes:
        out.append(f"什么都没改：{p.name} 已经接好了。")
    elif dry_run:
        out.append("什么都没改（--dry-run）。去掉 --dry-run 再运行一次，就照上面做。")
    return "\n".join(out + [""] + plan.first_order)
