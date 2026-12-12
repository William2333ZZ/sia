"""外部项目的 Run（受保护的内核，ADR-0025）：工作项指向一个登记过的项目，实现区是那个项目的副本，
检查跑登记的那条命令，过审后由内核推分支、开 PR、合并进项目仓库。不动 SIA 自己的版本，不做防砖化检查。

- 登记：内核配置 "projects": {"<名字>": {"repo": "所有者/仓库", "branch": "main", "check": ["npm", "test"]}}，
  只有决定方用 `sia project add` 写。没写 projects 时一切照旧。
- 指向：工作项带标签 project:<名字>。批准时锁定（items.json 的 lock 里记下 project；SIA 自改记成 null），
  之后改标签不改归属。锁定里没有这个键的（早于这项功能的），一律当 SIA 自改。
- 真相：项目仓库在 GitHub 上的目标分支。内核在自己的存储里留一份裸仓库（只是取下来的缓存）。
- 凭据：只有内核推送、开 PR、合并（它现有的 GitHub 登录）。实例读得到 GitHub 登录的配置下（钥匙串开着），
  项目 Run 拒绝开工。
- 交回再碰就拒绝：改了 .github/、目标含 .. 或以 / 开头的符号链接、子模块。
- 同一项目并行：每个 Run 记下开工时的提交（base_commit）；合并时拿这个项目的锁，分支动过就在镜像里用
  git merge-tree 三方合并（保留模式和符号链接），合不上或合后的树没过形状检查、检查交回动手方。
- 内核这边的 git 一律不读全局和系统配置、不跑过滤器和钩子；树落到目录、目录存成树都由这里自己做
  （不用 git archive，不受 .gitattributes 影响），保证检查的那棵树就是推出去的那棵。
- 项目的任何问题都不影响派活循环和 SIA 自己的 Run：派活循环里只做登记查表；取仓库、检出都在这次 Run
  自己的总控进程里做，出错按暂停（网络）或拒绝（别的）收尾。
"""

from __future__ import annotations

import json
import re
import shlex

from kernel import config, line_packages, project_tree, runs
from kernel.limits import ConfigError
from kernel.records import brief


KIND = "project"
LABEL_PREFIX = "project:"
BRANCH_PREFIX = "sia/"
# GitHub 的所有者：字母数字和连字符，不以连字符开头；仓库名：字母数字和 . _ -，不以 - 或 . 开头。
REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
BRANCH_PART_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
MAX_CHECK_ARGS = 20
MAX_CHECK_ARG = 500
MAX_GOAL = 4000


# ====================================================================== 登记

def _branch_ok(b) -> bool:
    """每一段都是字母数字开头的普通名字，不以 .lock 或 . 结尾，不含 ..；不是 HEAD；不在 sia/ 下（不分大小写）。"""
    if not isinstance(b, str) or len(b) > 200 or b == "HEAD" or b.lower().startswith(BRANCH_PREFIX):
        return False
    parts = b.split("/")
    return all(BRANCH_PART_RE.fullmatch(x) and not x.endswith((".lock", ".")) and ".." not in x for x in parts)


def _check_ok(c) -> bool:
    return (isinstance(c, list) and 0 < len(c) <= MAX_CHECK_ARGS
            and all(isinstance(x, str) and x and len(x) <= MAX_CHECK_ARG and "\0" not in x for x in c))


def registry(raw: dict) -> tuple[dict[str, project_tree.Project], str]:
    """（登记的项目, 配置写错时的原因）。没写 projects 是 ({}, "")。写错了整份不用，项目的活都不派。"""
    projects = raw.get("projects") if isinstance(raw, dict) else None
    if projects is None:
        return {}, ""
    if not isinstance(projects, dict):
        return {}, "内核配置的 projects 要写成 {\"名字\": {...}}"
    out = {}
    for name, p in projects.items():
        if not isinstance(name, str) or not line_packages.NAME_RE.fullmatch(name):
            return {}, f"项目名 {brief(repr(name), 40)} 不合格（小写字母、数字和连字符，最长 40 个字）"
        if name == "sia":
            return {}, "项目不能叫 sia（这个名字是 SIA 自己的）"
        if not isinstance(p, dict) or not isinstance(p.get("repo"), str) or not REPO_RE.fullmatch(p["repo"]):
            return {}, f"项目 {name} 的 repo 要写成 \"所有者/仓库\""
        branch = p.get("branch", "main")
        if isinstance(branch, str) and branch.lower().startswith(BRANCH_PREFIX):
            return {}, f"项目 {name} 的 branch 不合格（不能以 {BRANCH_PREFIX} 开头，那是 SIA 交付用的分支）"
        if not _branch_ok(branch):
            return {}, (f"项目 {name} 的 branch {brief(repr(branch), 60)} 不是一个能用的分支名（每一段以字母、数字或下划线开头，"
                        "不能是 HEAD，不能以 . 或 .lock 结尾，不能含 ..）")
        if not _check_ok(p.get("check")):
            return {}, f"项目 {name} 的 check 要写成命令的参数列表，例如 [\"npm\", \"test\"]"
        if p.get("queue", "sia") not in ("sia", "own"):
            return {}, f"项目 {name} 的 queue 只能写 \"own\" 或 \"sia\""
        if not isinstance(p.get("goal", ""), str) or len(p.get("goal", "")) > MAX_GOAL:
            return {}, f"项目 {name} 的 goal 要写成一段文字，最长 {MAX_GOAL} 个字"
        if p.get("line") is not None and not (isinstance(p["line"], str) and line_packages.NAME_RE.fullmatch(p["line"])):
            return {}, f"项目 {name} 的 line 要写一条 Line 的名字（小写字母、数字和连字符）"
        same = next((q for q in out.values() if (q.repo.lower(), q.branch) == (p["repo"].lower(), branch)), None)
        if same:
            return {}, f"项目 {name} 和 {same.name} 是同一个仓库的同一个分支（{p['repo']} 的 {branch}），只许登记一个名字"
        out[name] = project_tree.Project(name, p["repo"], branch, tuple(p["check"]), p.get("queue") == "own",
                            p.get("goal", "").strip(), p.get("line"))
    return out, ""


def registered(k) -> dict[str, project_tree.Project]:
    return registry(k.config.raw())[0]


def label_of(labels) -> str | None:
    """工作项标签里指向的项目名；没有 project: 标签是 None。"""
    for lab in labels or ():
        if isinstance(lab, str) and lab.startswith(LABEL_PREFIX):
            return lab[len(LABEL_PREFIX):]
    return None


def target_of(item: dict | None) -> str | None:
    """这张工作项属于哪个项目：只看锁定时记下的（order_queue.take_next 放进 item["project"]）；没有就是 SIA 自改，不看现在的标签。"""
    return (item or {}).get("project")


def not_dispatchable(k, item: dict) -> str:
    """指向项目、但现在不能派的原因（项目没登记、配置写错、Line 没装）；能派或不是项目的活返回空串。"""
    name = target_of(item)
    if name is None:
        return ""
    reg, problem = registry(k.config.raw())
    if problem:
        return f"内核配置里的 projects 写错了（{problem}），项目的活都不派"
    if name not in reg:
        return f"指向的项目 {brief(name, 40)} 没有登记（`sia project add` 登记）"
    return line_problem(k, name)


def line_of(k, project: str | None):
    """Which Line the Runs of `project` run on: the one its registration names, else the home's "line", the default
    for projects that name none (project None asks for that default). None: SIA's built-in default Line.
    The home's "line" is returned as written; line_problem checks it. Every read of a Line choice goes through here."""
    raw = k.config.raw()
    p = registry(raw)[0].get(project)
    return p.line if p and p.line else raw.get("line")


def line_problem(k, project: str | None = None) -> str:
    """Why the Line the Runs of `project` would run on can't be used now; "" when it can, or when none is named.
    project None: the home's default Line."""
    name = line_of(k, project)
    if name is None:
        return ""
    reg = registered(k)
    if project in reg and reg[project].line:  # the registry already checked how its name is written
        where, whose = f"项目 {project} 登记的", f"{project} 的活不派"
    else:
        where = "内核配置里写的"
        whose = "没写自己 Line 的项目的活不派" if any(p.line for p in reg.values()) else "项目的活都不派"
        if not isinstance(name, str) or not line_packages.NAME_RE.fullmatch(name):
            return f"内核配置里的 line 要写一条 Line 的名字（小写字母、数字和连字符），{whose}"
    if line_packages.line_current(k, name) is None:
        return f"{where} Line {name} 还没装（`sia line install <目录>`），{whose}"
    return ""


def line_users(k) -> dict[str, list[str]]:
    """{Line name: the registered projects whose Runs run on it}, in name order."""
    out: dict[str, list[str]] = {}
    for name in sorted(registered(k)):
        if (line := line_of(k, name)) is not None:
            out.setdefault(line, []).append(name)
    return out


def lines_text(k) -> str:
    """`sia line list`。"""
    out, users = [], line_users(k)
    own = any(p.line for p in registered(k).values())
    for home in sorted(x for x in line_packages._lines(k).glob("*") if x.is_dir() and line_packages.NAME_RE.fullmatch(x.name)):
        n, default = line_packages.line_current(k, home.name), line_of(k, None) == home.name
        meta = json.loads((home / str(n) / "meta.json").read_text()) if n else {}
        used = ("，项目的活用它" if default and not own else
                f"，{'、'.join(users[home.name])} 的活用它" if home.name in users else "")
        out.append(f"- {home.name}：第 {n} 份（指纹 {meta.get('digest', '')[:12]}，{meta.get('at', '')} 装的；"
                   f"一共 {len(line_packages._line_numbers(home))} 份）" + used + ("；没写自己 Line 的项目默认用它" if default and own else ""))
    return "\n".join(["装了的 Line：", *out]) if out else "还没有装 Line（`sia line install <目录>`）。"


def add(k, name: str, repo: str, check: str, branch: str = "main") -> tuple[bool, str]:
    """决定方的 `sia project add`：写进内核配置。"""
    try:
        argv = shlex.split(check or "")
    except ValueError as e:
        return False, f"没有登记：检查命令写得不对（{e}）。"
    try:
        with k.config.rewrite() as raw:
            projects = dict(raw.get("projects") or {}) if isinstance(raw.get("projects"), dict) else {}
            before = projects.get(name) if isinstance(projects.get(name), dict) else {}
            projects[name] = {"repo": repo, "branch": branch, "check": argv,
                              **{key: before[key] for key in ("queue", "goal", "line") if key in before}}
            _, problem = registry({"projects": projects})
            if problem:
                raise config.Unchanged(problem)
            raw["projects"] = projects
    except config.Unchanged as e:
        return False, f"没有登记：{e}。"
    k.record.event("project_registered", None, project=name, repo=repo, branch=branch, check=argv)
    hint = _branch_hint(k, project_tree.Project(name, repo, branch, tuple(argv)))
    return True, (f"已登记项目 {name}：{repo} 的 {branch} 分支，检查命令 `{shlex.join(argv)}`。"
                  f"给工作项加标签 {LABEL_PREFIX}{name}，批准后就派给这个项目。" + hint)


def goal_of(k, name: str) -> str:
    p = registered(k).get(name)
    return p.goal if p else ""


def set_goal(k, name: str, goal: str) -> tuple[bool, str]:
    """决定方的 `sia project goal <名字> "<目标>"`。"""
    try:
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            raw["projects"][name]["goal"] = goal.strip()
            _, problem = registry(raw)
            if problem:
                raise config.Unchanged(problem)
    except config.Unchanged as e:
        return False, f"没有改：{e}。"
    k.record.event("project_goal_set", None, project=name, goal=goal.strip())
    return True, f"{name} 的目标记下了，分诊 Agent 判它的后续单时读这一段。"


def set_queue(k, name: str, queue: str) -> tuple[bool, str]:
    """决定方的 `sia project queue <名字> own|sia`：这个项目的单提在哪个仓库（ADR-0027）。"""
    reg, problem = registry(k.config.raw())
    if problem or name not in reg:
        return False, f"没有改：{problem or f'项目 {name} 没有登记（先 `sia project add`）'}。"
    p = reg[name]
    if queue == "own" and (why := own_queue_problem(k, p)):
        return False, f"没有改：{why}"
    try:
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            raw["projects"][name]["queue"] = queue
    except config.Unchanged as e:
        return False, f"没有改：{e}。"
    k.record.event("project_queue_set", None, project=name, queue=queue)
    return True, (f"{name} 的单现在提在 {p.repo}，批准写 `sia approve {name}#编号`。" if queue == "own" else
                  f"{name} 的单现在提在 SIA 的仓库，加标签 {LABEL_PREFIX}{name}。{p.repo} 里的单不再派，批准记录留着。")


def set_line(k, name: str, line: str | None) -> tuple[bool, str]:
    """决定方的 `sia project line <名字> [<Line>]`：这个项目之后开工的 Run 走哪条装好的 Line；不写 Line 就跟主目录的默认。
    正在做的 Run 照旧用开工时定下的那一份。"""
    if line is not None and not (line_packages.NAME_RE.fullmatch(line) and line_packages.line_current(k, line) is not None):
        return False, f"没有改：没装过叫 {brief(line, 40)} 的 Line（先 `sia line install <目录>`，`sia line list` 看装了哪些）。"
    try:
        with k.config.rewrite() as raw:
            _registered_in(raw, name)
            if line is None:
                raw["projects"][name].pop("line", None)
            else:
                raw["projects"][name]["line"] = line
    except config.Unchanged as e:
        return False, f"没有改：{e}。"
    k.record.event("project_line_set", None, project=name, line=line)
    if line is not None:
        return True, (f"{name} 之后开工的 Run 走 Line {line}（现在是第 {line_packages.line_current(k, line)} 份）。"
                      "正在做的照旧用开工时那一份。")
    default = line_of(k, name)
    return True, (f"{name} 不再自己指定 Line，之后开工的 Run 走主目录默认的"
                  + (f" Line {default}。" if default else " SIA 自带的 Line。") + "正在做的照旧用开工时那一份。")


def own_queue_problem(k, p: project_tree.Project) -> str:
    """Why p's Orders can't be filed in p's own repo now (ADR-0027); "" when they can."""
    try:
        seen = project_tree.channel(k, p).visibility()
    except (ConfigError, ValueError) as e:
        return f"查不出 {p.repo} 是不是私有仓库、有没有开 issue（{brief(str(e), 200)}）。"
    if not seen["private"]:
        return f"{p.repo} 是公开仓库。内核会往单上写理由和你的答复，公开仓库里那是对外发布。"
    if not seen["issues"]:
        return f"{p.repo} 没有开 issue，请先在 GitHub 的仓库设置里打开。"
    left = _still_in_sia(k, p.name)
    if left:
        return (f"SIA 仓库里还有 {p.name} 的活没了结：{'、'.join(left)}。两边都留着，同一件事会做两遍。\n"
                "正在做、停着的：等它做完，或用 `sia abandon <第几次>` 放弃。批准了还没做的：在 GitHub 上关掉 SIA 仓库的那张，"
                f"改完以后在 {p.repo} 照抄一张再批准。都了结了再改一次。")
    return ""


def _registered_in(raw: dict, name: str) -> None:
    """Inside `k.config.rewrite()`: the registry as it is now must be sound and hold `name`, else config.Unchanged."""
    reg, problem = registry(raw)
    if problem or name not in reg:
        raise config.Unchanged(problem or f"项目 {name} 没有登记（先 `sia project add`）")


def _still_in_sia(k, name: str) -> list[str]:
    """SIA 仓库里还没了结的这个项目的活：没结束的 Run、批准了还开着的单（查不到开没开的也算）。"""
    from kernel import desks
    desk = desks.sia(k)
    doing = [a for a in k.runs.all() if a.get("kind") == KIND and a["project"]["name"] == name
             and not a.get("order") and runs.unfinished(a)]
    busy = desks.on(desk, doing)
    out = [f"第 {a['number']} 次 Run（{desks.show(a)}）" for a in doing]
    for n, rec in sorted((int(x), r) for x, r in desk.items.load().items()):
        if n in busy or not rec.get("approved") or (rec.get("lock") or {}).get("project") != name:
            continue
        try:
            issue = desk.gh.get_issue(n)
            closed = issue is None or issue["state"] != "open"
        except ConfigError:
            closed = False
        if not closed:
            out.append(f"已批准的 {desk.show(n)}")
    return out


def _branch_hint(k, p: project_tree.Project) -> str:
    """登记时看一眼分支在不在：只提示，不拒绝。"""
    try:
        refs = project_tree._remote_refs(k, p, project_tree.channel(k, p))
    except (ConfigError, OSError) as e:
        return f"\n提示：没连上项目仓库，分支在不在没查（{brief(str(e), 200)}）。"
    problem = project_tree.missing_branch(p, refs)
    if problem:
        return f"\n提示：{problem}。这样不会开工；分支名写错了的话，请带 --branch 再登记一次。"
    return "" if refs else "\n提示：项目仓库现在是空的，第一单做完时内核会建出这个分支。"


def list_text(k) -> str:
    reg, problem = registry(k.config.raw())
    if problem:
        return f"内核配置里的 projects 写错了：{problem}。项目的活都不派。"
    if not reg:
        return "还没有登记外部项目（`sia project add <名字> <所有者/仓库> --check \"<命令>\"`）。"
    return "登记的外部项目：\n" + "\n".join(
        f"- {p.name}：{p.repo} 的 {p.branch} 分支，检查命令 `{p.check_text}`，工作项标签 {LABEL_PREFIX}{p.name}；目标："
        + (brief(p.goal, 200) or "还没有写（`sia project goal`）") + _line_said(k, p) + _local_repo(k, p)
        for p in reg.values())


def _line_said(k, p: project_tree.Project) -> str:
    line = line_of(k, p.name)
    return "" if line is None else f"；走 Line {line}" + ("" if p.line else "（主目录默认的）")


def _local_repo(k, p: project_tree.Project) -> str:
    """不连 GitHub 时，项目的仓库是本机上的一个裸仓库：告诉决定方在哪，往里推、从里取。"""
    if (k.config.raw().get("github") or {}).get("kind") != "local":
        return ""
    return f"；仓库在本机 {project_tree.channel(k, p).git_remote()[0]}"


def status_line(k) -> str:
    """`sia status` 里的一行：登记了哪些项目；指向没登记项目的已批准工作项不派。没写 projects、也没有这种单就是空串。"""
    from kernel import desks, project_queues
    reg, problem = registry(k.config.raw())
    blocked = []
    for n, rec in sorted(desks.sia(k).items.load().items(), key=lambda kv: int(kv[0])):
        name = (rec.get("lock") or {}).get("project")
        if rec.get("approved") and name is not None and (problem or name not in reg):
            blocked.append(f"#{n}（指向 {name}）")
    here = {d.items.file: d for d in desks.own_queues(k)}
    orphans = [f"{f.parents[3].name}#{n}（{f.parents[1].name}/{f.parent.name}）"
               for f in sorted((k.kernel_dir / "state" / "projects").glob("*/queue/*/*/" + desks.sia(k).items.file.name))
               if f not in here for n, rec in json.loads(f.read_text()).items() if rec.get("approved")]
    down = [x for d in here.values() if (x := project_queues.trouble_text(d))]
    down += [x + "。" for x in (line_problem(k), *(line_problem(k, p.name) for p in reg.values() if p.line)) if x]
    if not reg and not problem and not blocked and not orphans:
        return "\n".join(down)
    line = (f"内核配置里的 projects 写错了：{problem}。" if problem else
            "外部项目：" + ("、".join(f"{p.name}（{p.repo}）" for p in reg.values()) or "没有登记") + "。")
    if blocked:
        line += "指向没登记项目的已批准工作项不派：" + "、".join(blocked) + "（`sia project add` 登记后自动派）。"
    if orphans:
        line += ("已批准、但那个项目现在的队列不在那个仓库，不派：" + "、".join(orphans)
                 + "（`sia project add`、`sia project queue … own` 指回去之后自动派）。")
    return "\n".join([line, *down])
