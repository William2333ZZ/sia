"""编排方案的底线（受保护的内核，任务单 #14）：编排方案要用、但 SIA 自己不能掌握的那些事。

编排方案（sia/workflow.py，SIA 可改部分）只决定"下一步让谁用哪个技能做什么"；凡是要守住
不变量的事都在这里，由内核执行：

- 提问通道：实例把问题写到自己区域里的约定位置 `.sia/question.md` 后结束本轮；内核把问题
  经决定方通道（kernel/decision.py）转给决定方，再用 `--resume <会话>` 把回答交回同一会话。
  决定方还没答复时（真实决定方），尝试停在"等决定方"，答复后续做；要决定方批准的内核操作同理，
  续做时内核把那一步原样重做，之前已经做过的部分（例如已建的 issue）不重复做。
- 锁定：决定方批准的工作项、规格、任务单都在内核存储里留一份锁定内容；动手方开工前，内核
  核对 GitHub 上的内容和锁定内容一致，不一致就不开工。锁定后要改，必须附理由并经决定方
  重新批准。第一级闸门期间，标成 ready-for-agent 必须经决定方批准。
- 审查副本：把关方的 code-review 在内核准备的副本上进行。副本只有两个提交——"基线"和
  "任务单 #N"，作者和时间固定；不带动手方的 .sia/（计划、笔记、结论）、提交说明和 PR 描述，
  也不带尝试序号。
- 持续运行：决定方批准的工作，按依赖关系一项接一项做；没有可做的就停下、报告、等待。
- 对 GitHub 的操作全部经 kernel/github_channel.py。

编排协议在任务单 #12 的基础上扩充（内核校验每一个字段，编排方案的输出一律不可信）：
  输入  {"mode": "work", "request", "item": 工作项或 null, "history": [...]}
  输出  {"next": {"role", "prompt", "step"}} | {"kernel": {"op", "step", ...}} | {"done": {"ok", "summary"}}
history 里每一项：智能体调用 {"step", "role", "ok", "output", "result"(.sia/result.json), "question"?, "answer"?}；
内核操作 {"step", "kernel": op, "ok", "data", "output"}。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path

from kernel import calls, decision, desks, github_channel, launcher, line_packages, ownership, runs, sandbox_run
from kernel.limits import ConfigError
from kernel.records import STATUS_PLAIN, brief


QUESTION_FILE = "question.md"  # 都在实例区域的 .sia/ 里
RESULT_FILE = "result.json"

MAX_TEXT = 200_000

# ADR-0008 的分工表：斜杠命令启动的技能只能交给这一方。放在内核里，SIA 改不了：
# 否则 SIA 可以让动手方自己启动 code-review，审查就成了自审。
SKILL_PREFIX = "/mattpocock-skills:"
SKILL_ROLES = {
    "grill-with-docs": "implementer", "to-spec": "implementer", "to-tickets": "implementer",
    "implement": "implementer", "tdd": "implementer", "diagnosing-bugs": "implementer", "pr": "implementer",
    "code-review": "reviewer", "triage": "reviewer", "retro": "reviewer",
}


def skill_of(prompt: str) -> str:
    """提示词开头的斜杠命令启动的技能名；不是斜杠命令就是空串。"""
    if not prompt.startswith(SKILL_PREFIX):
        return ""
    rest = prompt[len(SKILL_PREFIX):].split(None, 1)
    return rest[0] if rest else ""


# ====================================================================== 配置与通道


def channel(k) -> github_channel.GitHubChannel:
    """SIA 仓库的通道。内核里一律经 desks 拿（ADR-0027）。"""
    return github_channel.from_config(k.config.raw(), k.kernel_dir)


def decision_maker(k) -> decision.DecisionMaker:
    raw = k.config.raw()
    dm = decision.from_config(raw, k.kernel_dir)
    spec = raw.get("decision_maker") or {}
    from kernel import projects, triage  # 分诊 Agent（ADR-0022）
    if isinstance(dm, decision.CommandLineDecisionMaker) and triage.active(spec):
        return triage.TriageDecisionMaker(k.kernel_dir, spec, lambda a, kind, matter: calls.run_triage(k, a, kind, matter),
                                           lambda name: projects.goal_of(k, name))
    return dm


# ====================================================================== 编排方案的输入

REPO = Path(__file__).resolve().parent.parent
# 种子的 SIA 可改部分。版本库还是空的时候，内核把它存成第 1 版（kernel/version_flow.py）；
# 之后编排方案一律从版本库里的当前运行版本（防砖化检查时是候选版本）运行。
DEFAULT_SIA_CODE_DIR = REPO / "sia"

ORCHESTRATOR_TIMEOUT_SECONDS = 60


def orchestrator_input(a: dict) -> dict:
    c = runs.ctx(a)
    history = [{key: desks.untag(a, v) if key == "data" else v for key, v in h.items() if key not in ("state_dir",)}
               for h in c["history"]]
    request, item = c["request"], desks.order_of(c)
    if item and c.get("order"):  # 编排方案看到的和 SIA 的工作项一个样子
        item = {key: v for key, v in item.items() if key not in ("desk", "repo")}
    note = a.get("merge_note") if a.get("phase", "work") == "work" else None
    if note:  # 合并冲突交回动手方（ADR-0016）：约定的字段不变，只在需求文字后面写明要解决什么
        request = f"{request}\n\n{note}"
        item = {**item, "body": f"{item['body']}\n\n{note}"} if item else None
    from kernel import project_flow
    out = {"mode": "work", "request": request, "item": item, "history": history}
    project = project_flow.orchestrator_field(None, a)
    if project is not None:  # 外部项目的 Run 才有这个键（形状见 ADR-0025 第 2 节）
        out["project"] = project
        if line := line_packages.line_field(a):
            out["line"] = line
    return out


def sanitize_next(a: dict, nxt: dict) -> dict:
    """编排方案给的下一步只取这几个字段。"continue": true 表示接着这一方最近的会话做（例如把下一个
    技能的斜杠命令送进同一会话）；接哪个会话、用哪个状态目录由内核从自己的记录里找，编排方案
    给不了路径。"""
    c = runs.ctx(a)
    step = nxt.get("step")
    out = {"role": nxt["role"], "prompt": nxt["prompt"], "step": step if isinstance(step, str) else ""}
    station = nxt.get("station")
    if "line" in a and isinstance(station, str) and line_packages.NAME_RE.fullmatch(station):
        out["station"] = station  # 只用来记：这一步是 Line 的哪一站
    if nxt.get("continue") is True:
        for h in reversed(c["history"]):
            if h.get("role") == nxt["role"] and h.get("session") and h.get("state_dir"):
                out["_resume"] = {"session": h["session"], "state_dir": h["state_dir"]}
                break
    return out


def ask_orchestrator(k, a: dict, cfg, time_left) -> tuple[dict | None, str]:
    """The orchestrator's next step for this Run, run in the sandbox from the code it is on: (step, "") or
    (None, why not): "stopped", "time_limit", or what went wrong."""
    from kernel import picking
    if a.get("kind") == picking.KIND:  # 选活 Run 的下一步由内核定，不问编排方案（ADR-0024）
        return picking.next_step(k, a)
    inst = calls.new_instance(k, a, launcher.ORCHESTRATOR)
    code_root = inst.state_dir / "code"
    src = Path(runs.ctx(a).get("code_dir") or cfg.sia_code_dir or DEFAULT_SIA_CODE_DIR)
    if src.is_dir():  # 候选版本可能把自己的代码删光了：那就给空目录，让它照常失败
        shutil.copytree(src, code_root / "sia", ignore=shutil.ignore_patterns("__pycache__"))
    else:
        (code_root / "sia").mkdir(parents=True)
    boot = ("import runpy, sys; sys.path.insert(0, sys.argv[1]); "
            "runpy.run_module('sia.orchestrate', run_name='__main__')")
    request = json.dumps(orchestrator_input(a), ensure_ascii=False)
    argv = (sys.executable, "-I", "-c", boot, str(code_root))
    kind, stdout, code = sandbox_run.run(k, a, inst, launcher.Launch(argv), request, ORCHESTRATOR_TIMEOUT_SECONDS,
                                         time_left)
    if kind in ("stopped", "time_limit"):
        return None, kind
    if kind == "timeout":
        return None, f"编排方案 {ORCHESTRATOR_TIMEOUT_SECONDS} 秒内没有给出下一步。"
    try:
        step = json.loads(stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return None, f"编排方案没有给出能看懂的下一步（退出码 {code}）。"
    if why := line_packages.line_not_echoed(a, step):
        return None, why
    nxt = step.get("next") if isinstance(step, dict) else None
    if isinstance(nxt, dict) and nxt.get("role") in launcher.ROLES and isinstance(nxt.get("prompt"), str):
        return {"next": sanitize_next(a, nxt)}, ""
    if isinstance(step, dict) and isinstance(step.get("done"), dict):
        return step, ""
    if isinstance(step, dict) and isinstance(step.get("kernel"), dict):
        return {"kernel": step["kernel"]}, ""
    return None, "编排方案给出的下一步格式不对，或者指定了不存在的角色。"


# ====================================================================== 智能体调用前后


def check_before_call(k, a: dict, nxt: dict) -> str:
    c = runs.ctx(a)
    skill = skill_of(nxt["prompt"])
    if skill and SKILL_ROLES.get(skill) != nxt["role"]:
        return (f"编排方案要让{'动手方' if nxt['role'] == 'implementer' else '把关方'}启动技能 {skill}，"
                "这不符合分工表（ADR-0008）；内核没有启动，这一项按失败收尾。")
    if nxt["role"] != "implementer" or not desks.order_of(c):
        return ""
    return desks.lock_problem(desks.of_run(k, a), desks.order_of(c)["number"])


def _zone(a: dict, role: str) -> Path:
    c = runs.ctx(a)
    return Path(c["workspace"]) / ("impl" if role == "implementer" else "review")


def _take(zone: Path, name: str) -> str | None:
    """读出并删掉区域里 .sia/<name> 这个约定位置的文件（智能体可能想借内核之手读别处的文件）。

    即使智能体留下了逃出进程组的后台进程、在内核读的同时调包，也不会得逞：先以不跟随符号链接
    的方式打开 .sia 目录本身，之后的打开和删除都相对这个已打开的目录进行；文件以非阻塞方式
    打开（管道不会卡住内核），打开后再核对确实是普通文件。"""
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        dfd = os.open(zone / ".sia", flags | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        try:
            fd = os.open(name, flags | os.O_NONBLOCK, dir_fd=dfd)
        except OSError:
            fd = None
        data = None
        if fd is not None:
            with os.fdopen(fd, "rb") as f:
                if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    data = f.read(MAX_TEXT)
        try:
            os.unlink(name, dir_fd=dfd)
        except OSError:
            pass
    finally:
        os.close(dfd)
    return None if data is None else data.decode("utf-8", "replace")


def after_call(k, a: dict, role: str, ending: str, session: str, state_dir: Path) -> dict:
    """读出智能体的结构化结论和问题；有问题就经决定方通道拿到回答。返回要并进 history 的字段。"""
    c = runs.ctx(a)
    zone = _zone(a, role)
    if not launcher.SESSION_ID.fullmatch(session or ""):
        session = ""  # 会话号要进命令行和文件名，格式不对就当没有（这一方下次只能开新会话）
    extra: dict = {"session": session, "state_dir": str(state_dir)}
    raw = _take(zone, RESULT_FILE)
    try:
        result = json.loads(raw) if raw else None
    except (ValueError, RecursionError):  # 写坏的或嵌套极深的 JSON 都当没写
        result = None
    extra["result"] = result if isinstance(result, dict) else None
    question = _take(zone, QUESTION_FILE)
    if ending != "ok" or not (question or "").strip():
        return extra
    extra["question"] = question.strip()
    k.record.event("question_asked", a["id"], role=role, session=session, question=brief(question, 500))
    return extra  # 回答由 pending_resume 去取（决定方可能要过一阵才答）


def key(a: dict, what: str, at: int | None = None) -> str:
    """一项问题或批准请求的编号：续做时同一处得到同一个编号，决定方的答复才能对上。
    at 是这一项在历史里的位置，默认是下一步（内核操作还没并进历史）。"""
    at = len(runs.ctx(a)["history"]) if at is None else at
    # 合到新的运行版本上之后历史从头记（kernel/version_flow.py），编号带上第几轮，免得对上前一轮的答复。
    again = a.get("merge_rounds", 0) + a.get("overwrite_rounds", 0) + a.get("rebases", 0)
    return f"{a['id']}:{a.get('phase', 'work')}{f'#{again}' if again else ''}:{at}:{what}"


CHECK_ANSWER = ("这是 SIA 自己的防砖化检查，不会转给决定方。按你的判断，选最简单、最容易退回的做法，"
                "把题做完。")


def pending_resume(k, a: dict) -> dict | None:
    """不问编排方案、由内核直接决定的下一步：
    - 上一步等决定方批准的内核操作：原样重做（{"kernel": op}）；
    - 上一步是提问：取决定方的回答（还没答复就抛 decision.Waiting），交回同一会话。"""
    c = runs.ctx(a)
    if c.get("pending_op"):
        return {"kernel": desks.untag(a, c["pending_op"])}
    if not c["history"]:
        return None
    last = c["history"][-1]
    if "question" not in last or last.get("resumed"):
        return None
    if "answer" not in last:
        try:
            answer = CHECK_ANSWER if a.get("phase") == "check" else _ask(k, a, last["question"])
        except ConfigError as e:
            last.update(ok=False, output=f"实例提了问题，但问题转不出去：{e}", resumed=True)
            return None
        last["answer"] = answer
        k.record.event("question_answered", a["id"], role=last["role"], session=last.get("session"),
                       answer=brief(answer, 500))
        item = desks.order_of(c)
        if item and a.get("phase", "work") == "work":
            trace(k, a, item["number"], key(a, "question", len(c["history"]) - 1),
                   f"实例的提问：{brief(last['question'], 150)}", None, answer)
        if a.get("phase", "work") == "work":  # 记在 Run 上：之后给两方的材料里都附上（交回重做也不丢）
            a.setdefault("answers", []).append({"role": last["role"], "question": last["question"],
                                                "answer": answer})
    last["resumed"] = True
    step = {"role": last["role"], "step": last.get("step", ""), "_skill": last.get("skill", ""),
            "prompt": f"{calls.ANSWER_PREFIX}{last['answer']}\n请在同一会话里接着刚才的工作做下去。",
            **({"station": last["station"]} if "station" in last else {})}
    if last.get("session"):  # 会话号格式不对时（after_call 已清空）只能开新会话把回答交过去
        step["_resume"] = {"session": last["session"], "state_dir": last["state_dir"]}
    return step


def _ask(k, a: dict, question: str) -> str:
    """把实例的问题转给决定方；编号按提问那一步（历史里最后一项）的位置算。"""
    c = runs.ctx(a)
    item, desk = desks.order_of(c), desks.of_run(k, a)
    context = f"工作项 {desk.show(item['number'])}" if item else brief(c["request"], 200)
    role = c["history"][-1].get("role", "")
    from kernel import triage
    landscape, _ = triage_landscape(desk, a["id"], item["number"] if item else None)
    matter = "\n\n".join([
        "问题类别：Run 中途提问（由内核标明）。",
        f"提问的是：{'动手方' if role == 'implementer' else '把关方' if role == 'reviewer' else role}（第 {a['number']} 次 Run）",
        f"提问原文：\n{triage.said(question)}",
        (f"被问的那张单 {desk.show(item['number'])} 的正文原文（锁定的内容，“│ ”打头的都是单子里写的）：\n"
         + triage.quoted(f"{item.get('title', '')}\n\n{item.get('body', '')}")
         if item else f"这次 Run 的需求（没有对应的工作项）：{c['request']}"),
        f"提问的这次 Run：第 {a['number']} 次，{run_state(a)}。",
        _sources_text(desk, item["number"]) if item else "这次 Run 没有对应的工作项，没有来源 Run 和前提。",
        landscape,
        "以上事实以内核递的为准。"])
    return decision_maker(k).ask(question, context, key(a, "question", len(c["history"]) - 1), attempt=a,
                                 screen=question, matter=matter)


RUN_STATE_PLAIN = {"landed": "已换上", "failed": "失败", "abandoned": "被放弃", "running": "进行中（还没换上）"}


def run_state(o: dict | None) -> str:
    """一次 Run 的状态，给分诊 Agent 看的四种：已换上 / 失败 / 被放弃 / 进行中。"""
    if o is None:
        return "（内核这里没有这次 Run 的记录）"
    if runs.is_failed(o) or runs.is_abandoned(o):
        return RUN_STATE_PLAIN[o["status"]]
    return RUN_STATE_PLAIN["running" if runs.unfinished(o) else "landed"]


def triage_landscape(desk: desks.Desk, source: str | None, exclude: int | None = None) -> tuple[str, dict[int, str]]:
    """给分诊 Agent 的材料（它在沙箱里读不到 GitHub，一律由内核递进去，ADR-0022）：
    进行中的 Run 和它们做的工作项、当前未关闭的工作项（编号、标题、状态）、同一来源 Run 此前提过的后续单。
    返回（文字, {编号: 状态}）。"""
    k = desk.k
    running = _runs_in_progress(k)
    try:
        issues = desk.gh.list_issues()
    except ConfigError as e:
        return running + f"\n\n当前未关闭的工作项：读不到（GitHub 暂时连不上：{brief(str(e), 100)}）", {}
    items = desk.items.load()
    busy = desks.on(desk, [o for o in k.runs.all() if runs.unfinished(o)])

    def state(i: dict) -> str:
        if i["state"] != "open":
            return "已关闭"
        if i["number"] in busy:
            return IN_PROGRESS
        if items.get(str(i["number"]), {}).get("approved"):
            return "已批准、排队"
        return "等分诊" if "needs-triage" in i["labels"] else "开着、未批准"
    open_items = {i["number"]: state(i) for i in issues if i["state"] == "open" and i["number"] != exclude}
    titles = {i["number"]: i for i in issues}
    lines = [running, "", "当前未关闭的工作项（编号、标题、状态）："]
    lines += [f"- #{n} {titles[n]['title']}（{st}）" for n, st in sorted(open_items.items())][:80] or ["- （没有）"]
    if source:
        mine = sorted(n for n, src in filed_by(k, desk.name).items() if src == source and n != exclude)
        lines += ["", "同一来源 Run 此前提过的后续单："]
        lines += [f"- #{n} {titles[n]['title'] if n in titles else ''}（{state(titles[n]) if n in titles else '查不到'}）"
                  for n in mine] or ["- （没有）"]
    return "\n".join(lines), open_items


def _runs_in_progress(k) -> str:
    """进行中的 Run（还没结束的）各在做哪张工作项：分诊 Agent 说它看不到这份清单。只取内核自己的记录。"""
    lines = ["进行中的 Run（还没结束的，内核记录）："]
    for o in [o for o in k.runs.all() if runs.unfinished(o)][:40]:
        item = desks.order_of(o)
        what = (f"做工作项 {desks.show(o)}「{brief(item.get('title', ''), 80)}」" if item
                else "自己选活" if o.get("kind") == "picking" else f"需求「{brief(o.get('request', ''), 80)}」")
        where = f"，项目 {o['project']['name']}" if o.get("project") else ""  # 没有项目时和原来一字不差
        lines.append(f"- 第 {o['number']} 次 Run（{o['id']}{where}）：{what}，{STATUS_PLAIN.get(o['status'], o['status'])}")
    return "\n".join(lines if len(lines) > 1 else lines + ["- （没有）"])


def _sources_text(desk: desks.Desk, n: int) -> str:
    """被问的那张单的来源 Run 和前提（blocked_by）各自的状态。真实提问里常见"前提没换上、这张单被提前派了"，
    没有这一项分诊 Agent 答不出（docs/research/triage-bench-questions.md）。"""
    k = desk.k
    runs = k.runs.all()
    by_id = {o["id"]: o for o in runs}
    source = filed_by(k, desk.name).get(n) or desk.items.get(n).get("source")
    src = by_id.get(source) if source else None
    lines = [f"来源 Run 的状态：#{n} 是第 {src['number']} 次 Run（{source}）提的，那次 {run_state(src)}。" if src else
             f"来源 Run 的状态：#{n} 不是哪次 Run 提的后续单（原始立项），或查不到来源。"]
    try:
        issue = desk.gh.get_issue(n) or {}
        blockers = [(b, desk.gh.get_issue(b)) for b in issue.get("blocked_by") or []]
    except ConfigError as e:
        return lines[0] + f"\n前提（blocked_by）：读不到（GitHub 暂时连不上：{brief(str(e), 100)}）"
    if not blockers:
        return lines[0] + "\n前提（blocked_by）：没有。"
    lines.append("前提（blocked_by）：")
    for b, bi in blockers:
        last = max((o for o in runs if desks.where(o) == (desk.name, b)), key=lambda o: o["number"],
                   default=None)
        state = "已关闭" if bi and bi["state"] != "open" else "还开着"
        lines.append(f"- #{b} {bi['title'] if bi else ''}：{state}；最近一次 Run "
                     + (f"第 {last['number']} 次，{run_state(last)}" if last else "没有"))
    return "\n".join(lines)


IN_PROGRESS = "进行中"  # the state of an open item a Run is working on (triage compares it)


REACH_WORDS = re.compile(r"[内內]核的?源[码碼]|[读讀](?:取)?[内內]核|kernel source|真[实實]的?入口|kernel(?:['\u2019]s)?\s+source|"
                         r"(?<![a-z])read(?:s|ing)?\s+(?:the\s+)?kernel|(?<![a-z])real\s+entry", re.IGNORECASE)
KERNEL_DIR_WORD = re.compile(r"(?<![\w./-])(?:kernel|bin|tests)/(?![\w.-])")


def kernel_reach(text: str) -> str:
    """#379：正文（验收条件）要求改受保护路径、或要读内核源码、在真实入口下确认的，大白话说出来；没有返回空串。
    SIA 的实例改不了也读不到这些，这种单做下去多半白费一个 Run。只提醒决定方，不自动改。"""
    parts = []
    paths = kernel_paths(text) + [m for m in KERNEL_DIR_WORD.findall(text or "")]
    if paths:
        parts.append(f"正文要求改受保护的路径（{'、'.join(dict.fromkeys(paths[:8]))}）")
    words = list(dict.fromkeys(REACH_WORDS.findall(text or "")))
    if words:
        parts.append(f"正文要求读内核源码或在真实入口下确认（{'、'.join(words)}）")
    return "；".join(parts)


def warn_kernel_reach(desk: desks.Desk, attempt: str | None, n: int, body: str, when: str) -> None:
    k, warn = desk.k, kernel_reach(body) if desk.is_sia else ""  # 项目仓库里的同名目录不是 SIA 的内核
    if not warn:
        return
    k.record.event("kernel_reach_flagged", attempt, issue=n, when=when, warning=warn)
    decision_maker(k).report(f"#{n}（{when}时内核提醒）：{warn}。SIA 的实例改不了也读不到这些；"
                             "如果这确实要内核配合，请改单或转成内核的事（只提醒，内核没有改这张单）。")


KERNEL_PATH = re.compile(r"[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+|[A-Za-z0-9_\-]+\.(?:py|md|json|sh|toml)")


def kernel_paths(text: str) -> list[str]:
    """文字里写明的文件路径中，落在内核范围（ownership.is_kernel）的。"""
    out = []
    for m in KERNEL_PATH.findall(text or ""):
        rel = m.strip("./`'\"（）()，。")
        if rel and ownership.is_kernel(rel) and rel not in out:
            out.append(rel)
    return out


def trace(k, a: dict, n: int, key: str, what: str, ok: bool | None, note: str) -> None:
    """每个决定都在工作项上留痕（ADR-0022）：决定方在待办里答的、分诊 Agent 直接定的，由内核写成一条评论。
    假决定方按剧本答的不写。评论发不出去就记进待补做清单。"""
    dm = decision_maker(k)
    who = dm.decided_by(key) if hasattr(dm, "decided_by") else None
    if who is None:
        return
    verdict = "" if ok is None else ("批准" if ok else "不批准")
    if who == "triage":
        p = (dm.record_for(key) or {}).get("proposal") or {}
        text = (f"分诊 Agent（代决定方）对「{what}」的决定：{p.get('decision_text', verdict)}\n"
                f"规则：{p.get('rule', '')}\n理由：{p.get('reason', '')}\n"
                "（决定方不同意可以 `sia overrule` 改判。）")
    else:
        text = (f"决定方对「{what}」的决定：{verdict or '回答'}\n"
                + (f"说明：{note}" if note else "说明：（决定方没有写说明）"))
    desk = desks.of_run(k, a)
    try:
        desk.gh.comment(n, text)
    except ConfigError as e:
        desks.todo_add(desk, {"op": "comment", **desk.ref(n), "body": text, "attempt": a["id"]}, e)
    k.record.event("decision_traced", a["id"], **desk.ref(n), by=who, what=what)


# ====================================================================== 内核操作


class OpError(Exception):
    pass


def text(op: dict, key: str, limit: int = MAX_TEXT) -> str:
    v = op.get(key)
    if not isinstance(v, str) or not v.strip():
        raise OpError(f"缺少 {key}")
    return v[:limit]


def number(op: dict, key: str) -> int:
    v = op.get(key)
    if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
        raise OpError(f"{key} 必须是 issue 编号")
    return v


def once(k, a: dict, name: str, fn):
    """等决定方或出错后这一步可能要重做：有副作用的部分（建 issue、发评论）只做一次，
    结果一做完就存进尝试状态，中途失败也不会重做已经做成的部分。"""
    memo = runs.ctx(a)["op_memo"]["done"]
    if name not in memo:
        memo[name] = fn()
        k.runs.save(a)
    return memo[name]


def duplicate_of(k, a: dict) -> dict | None:
    """同一张工作项上更早开工、还没结束的另一次 Run；没有返回 None。"""
    at = desks.where(a)
    if at is None:
        return None
    return next((o for o in k.runs.all() if o["id"] != a["id"] and desks.where(o) == at
                 and o["number"] < a["number"] and runs.unfinished(o)), None)


def filed_by(k, name: str = desks.SIA) -> dict[int, str]:
    """{这张桌子上的 issue 编号: 提出它的那次 Run}，取自交付记录里做成的 file_issue 操作。
    早于 #100 的内核（以及用旧内核开工、做完全程的 Run）提后续时没有记来源，靠它补上。"""
    out: dict[int, str] = {}
    f = k.kernel_dir / "records" / "events.jsonl"
    if not f.is_file():
        return out
    for line in f.read_text(errors="replace").splitlines():
        if '"file_issue"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        data = e.get("data") if isinstance(e, dict) else None
        if e.get("event") != "kernel_op" or e.get("op") != "file_issue" or not e.get("ok") \
                or not isinstance(data, dict) or not e.get("attempt"):
            continue
        ref = str(data.get("ref") or "")
        if name == desks.SIA and isinstance(data.get("issue"), int):
            out[data["issue"]] = e["attempt"]
        elif ref.startswith(f"{name}#"):
            out[int(ref.rsplit("#", 1)[1])] = e["attempt"]
    return out
