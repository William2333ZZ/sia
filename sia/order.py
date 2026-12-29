"""Order 草稿：字段、读取和“可派判据”（工作项 #191，#178 的第 1 步）。属于 SIA 可改部分。

格式说明见 docs/order-format.md。一份 Order 是一个 JSON 对象，字段（全部必须出现，可以是空的）：

- raw_request：Requester 的原话（非空字符串）；
- qa：问答记录，[{"question", "answer", "status"}]，status 是 "answered"（已答）、"inferred"（推断，写进摘要请对方确认）
  或 "pending"（待答）；已答必须有 answer；
- deliverable：要交什么（字符串）；
- out_of_scope：不含什么（字符串列表）；
- acceptance：验收条件（字符串列表，写成能观察到的结果）；
- line：选的 Line {"name", "reason"}，没有合适的 Line 就写 null；
- depends_on：前置依赖 [{"ref", "landed", "evidence"}]；landed 是 true / false，必须明确写出（null 表示没写明）；
- references：引用的别的工作项 [{"ref", "content"}]，content 是把内容抄进来的正文；
- status：状态，"draft" / "ready" / "blocked"；
- source：来源（可选，缺省按 "requester"）："requester"（有 Requester 的需求）或 "picking"（选活 Run 自提，#289）；
- serves：这张单让哪个自举验收条件变化（可选；选活来源必填，#341），写 docs/bootstrap-acceptance.md 里的编号如 "B2.3"；
- labels：草稿的标签（可选，目前只许 "kernel-line"，#676）；
- title：做完以后对用 SIA 的人好在哪里（可选；选活来源必填），一句话；
- why：今天哪里不行、对谁不行、记录里有次数就写次数（可选；选活来源必填），一段话。

读取时报缺什么、类型对不对（check_format）。能不能派由 judge 回答：不能派时列出每一条原因（Reason）。
本模块只判断，不派单：真正由 Intake 派单是 #178 的后续步骤。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOAL_PATH = ROOT / "docs" / "goal.md"
ACCEPTANCE_PATH = ROOT / "docs" / "bootstrap-acceptance.md"

STATUSES = ("draft", "ready", "blocked")
QA_STATUSES = ("answered", "inferred", "pending")
FIELDS = ("raw_request", "qa", "deliverable", "out_of_scope", "acceptance", "line", "depends_on", "references",
          "status")
OPTIONAL_FIELDS = ("source", "serves", "labels", "title", "why")
KERNEL_LINE_LABEL = "kernel-line"
LABELS = (KERNEL_LINE_LABEL,)  # 草稿目前只许带这一个标签（#676）
MAX_TITLE = 70  # 字
MAX_WHY = 400  # 字
TITLE_BAD_CHARS = ("`", "/", "\\", "_", "#", "(", ")")
_TITLE_DOT_ALNUM = re.compile(r"[.。](?=[^\W_])")  # 句号后面紧跟字母或数字（Unicode 字母算字母）
_LINE_BREAKS = ("\n", "\r", "\v", "\f", "\x85", "\u2028", "\u2029")
NO_KERNEL_FILES = "kernel_names_file"  # kernel-line 草稿写了改哪个文件：选活读不到 Kernel 代码，只写行为和验收
# 文件路径的样子：带目录的路径，或常见代码/配置后缀的文件名
# 只按 ASCII 判边界：汉字算 \w，会让“在kernel/keeper.py里”这类夹在中文中间的路径漏过。
_FILE_LIKE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+\.[A-Za-z0-9_]{1,5}"
    r"|[A-Za-z0-9_-]+\.(?:py|json|md|sh|toml|ya?ml|txt))(?![A-Za-z0-9_])"
)
SOURCES = ("requester", "picking")
MIN_DELIVERABLE = 10  # 字
MIN_ACCEPTANCE = 6  # 字，每一条
MIN_REF_CONTENT = 10  # 字

# 不能派的原因代码
NO_DELIVERABLE = "no_deliverable"
NO_ACCEPTANCE = "no_acceptance"
PENDING_QUESTION = "pending_question"
UNCOPIED_REFERENCE = "uncopied_reference"
DEPENDENCY_UNCONFIRMED = "dependency_unconfirmed"
DEPENDENCY_NOT_LANDED = "dependency_not_landed"
NO_LINE = "no_line"
THIN_DELIVERABLE = "thin_deliverable"
THIN_ACCEPTANCE = "thin_acceptance"
PLACEHOLDER_REFERENCE = "placeholder_reference"
STATUS_BLOCKED = "status_blocked"
PICKING_NOT_DRAFT = "picking_not_draft"
NO_GOAL_REF = "no_goal_ref"
NO_SERVES = "no_serves"  # 选活来源没写 serves，或写的编号在验收清单里不存在
SERVES_VOID = "serves_void"  # serves 指向已作废的条件
EMPTY_OUT_OF_SCOPE = "empty_out_of_scope"  # 选活来源的 out_of_scope 为空
GOAL_TEXT_MISMATCH = "goal_text_mismatch"  # raw_request 没照抄 goal.md 那一条的原文
REAL_ONLY_NOT_B28 = "real_only_not_b28"  # serves 指向“只能靠真实运行满足”的条件，但不是 B2.8
NO_PICKED_REFERENCE = "no_picked_reference"  # 第二类单要抄进所取的攒着的工作项（references 里带 #编号）
NO_PRIORITY = "no_priority"  # 第二类单要在 references 里写明所取工作项的优先级（p0/p1/p2）
SECOND_CLASS_SERVES = "B2.8"
NO_TITLE = "no_title"  # 选活来源没写 title 或为空
NO_WHY = "no_why"  # 选活来源没写 why 或为空
TITLE_MULTILINE = "title_multiline"  # title 不是一行
TITLE_TOO_LONG = "title_too_long"  # title 超过 70 个字
TITLE_ENDS_FULL_STOP = "title_ends_full_stop"  # title 以句号结尾
TITLE_BAD_CHAR = "title_bad_char"  # title 含反引号、/、\、_、#、(、) 之一
TITLE_DOT_IN_WORD = "title_dot_in_word"  # title 里句号后面紧跟字母或数字
TITLE_HAS_EVIDENCE = "title_has_evidence"  # title 含“实测”
WHY_MULTILINE = "why_multiline"  # why 有换行
WHY_TOO_LONG = "why_too_long"  # why 超过 400 个字
BAD_FORMAT = "bad_format"

# 命令行退出码：Python 自己不会用 3（找不到模块、读不了脚本是 1 或 2），所以 3 只可能是“不能派”。
EXIT_OK = 0
EXIT_UNREADABLE = 2
EXIT_NOT_DISPATCHABLE = 3
NOT_DISPATCHABLE_HEADER = "It cannot be dispatched yet:"

_REF = re.compile(r"#\d+")
_NUM = r"[一二三四五六七八九十0-9]+"
# 只认紧跟在 goal.md 后的“第N节第M条”或“附录第M条”，不认原文里碰巧出现的“第 1 条”
_GOAL_ITEM = re.compile(rf"goal\.md\s*(?:第\s*{_NUM}\s*节|附录)\s*第\s*{_NUM}(?:\s*[、，,]\s*{_NUM})*\s*条")


_GOAL_ITEM_PARTS = re.compile(
    rf"goal\.md\s*(?P<where>第\s*(?P<sec>{_NUM})\s*节|附录)\s*第\s*(?P<nums>{_NUM}(?:\s*[、，,]\s*{_NUM})*)\s*条")
_SERVES = re.compile(r"B\d+\.\d+")
_PRIORITY_LEAD = re.compile(r"（p[012]）")  # 条目内容开头的优先级，如“（p1）#452 …”
_CN = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _num(t: str):
    t = t.strip()
    if t.isdigit():
        return int(t)
    if len(t) == 2 and t[0] == "十":
        return 10 + _CN.get(t[1], 0)
    return _CN.get(t)


def _nospace(t: str) -> str:
    return re.sub(r"\s+", "", t)


def goal_items(text: str | None = None) -> dict:
    """goal.md 里可被引用的“条”：{(节号, 序号) 或 ("附录", 序号): 原文}。
    “第N节第M条”取第 N 节（“## 三、…”）里的编号条目“M. 原文”（原文不含序号）；
    “附录第M条”取附录里“### M. 标题”的标题文字。
    编号条目折成多行写时，紧跟其后的非空续行并入原文（遇空行、标题、列表或下一条为止）。"""
    if text is None:
        text = GOAL_PATH.read_text(encoding="utf-8")
    out: dict = {}
    sec = None
    cur = None  # 正在接续的条目 key：折成多行写的条，后面的行并入原文
    for ln in text.splitlines():
        if cur is not None:
            st = ln.strip()
            if st and not re.match(r"(#|[-*+>|]\s|\d+\.\s)", st):
                out[cur] += " " + st
                continue
            cur = None
        if ln.startswith("## "):
            if ln.startswith("## 附录"):
                sec = "附录"
            else:
                h = re.match(r"##\s+(\S+?)、", ln)
                sec = _num(h.group(1)) if h else None
            continue
        if sec == "附录":
            m = re.match(r"###\s+(\d+)\.\s*(.+?)\s*$", ln)
            if m:
                out[("附录", int(m.group(1)))] = m.group(2)
        elif isinstance(sec, int):
            m = re.match(r"(\d+)\.\s+(.+?)\s*$", ln)
            if m:
                cur = (sec, int(m.group(1)))
                out[cur] = m.group(2)
    return out


def _goal_text_problem(raw: str, items: dict):
    """raw_request 里每个“goal.md 第N节第M条”之后，是否包含那一条的原文（去空白后比较）。返回问题文字或 None。"""
    flat = _nospace(raw)
    for m in _GOAL_ITEM_PARTS.finditer(raw):
        sec = "附录" if m.group("where") == "附录" else _num(m.group("sec"))
        for n in re.split(r"[、，,]", m.group("nums")):
            key = (sec, _num(n))
            if key not in items:
                return f"goal.md 里没有“{m.group(0)}”里的第 {n.strip()} 条"
            if _nospace(items[key]) not in flat:
                return f"raw_request 没有照抄 goal.md 第 {n.strip()} 条的原文：{items[key]}"
    return None


def acceptance_conditions(text: str | None = None) -> dict:
    """docs/bootstrap-acceptance.md 里的条件：{编号: 是否作废}。作废标题的写法与 sia/bootstrap_check.py 同一规则。"""
    from sia.bootstrap_check import is_void_title
    if text is None:
        text = ACCEPTANCE_PATH.read_text(encoding="utf-8")
    return {m.group(1): is_void_title(m.group(2))
            for m in re.finditer(r"^- \*\*(B\d+\.\d+) ([^*]*)\*\*", text, re.MULTILINE)}


def real_run_only_conditions(text: str | None = None) -> set:
    """验收清单“只能靠真实运行满足的条件”一节里列出的 B 编号（从清单读，不写死）。"""
    if text is None:
        text = ACCEPTANCE_PATH.read_text(encoding="utf-8")
    sec = text.partition("## 只能靠真实运行满足的条件")[2].partition("\n## ")[0]
    return set(_SERVES.findall(sec))


def _norm_ref(ref: str) -> str:
    """"10"、" #10 " 都归成 "#10"；不是编号的原样去空白。"""
    r = ref.strip()
    m = re.fullmatch(r"#?(\d+)", r)
    return f"#{m.group(1)}" if m else r


class OrderError(ValueError):
    pass


@dataclass(frozen=True)
class Reason:
    code: str
    text: str


@dataclass(frozen=True)
class Judgement:
    ok: bool
    reasons: tuple = field(default_factory=tuple)

    def codes(self) -> list:
        return [r.code for r in self.reasons]

    def explain(self) -> str:
        if self.ok:
            return "It can be dispatched."
        return NOT_DISPATCHABLE_HEADER + " " + "; ".join(r.text for r in self.reasons)


def _is_strs(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _is_text(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def check_format(obj) -> list:
    """The list of problems with the form: missing fields, unknown fields, wrong types. An empty list means it can be read."""
    if not isinstance(obj, dict):
        return ["An Order is one JSON object"]
    out = [f"{k} is missing" for k in FIELDS if k not in obj]
    out += [f"{k} is not a field of an Order" for k in sorted(set(obj) - set(FIELDS) - set(OPTIONAL_FIELDS))]

    def bad(k, why):
        out.append(f"{k} {why}")
    if "raw_request" in obj and not _is_text(obj["raw_request"]):
        bad("raw_request", "must be text that is not empty: the requester's own words")
    if "deliverable" in obj and not isinstance(obj["deliverable"], str):
        bad("deliverable", "must be text")
    for k in ("out_of_scope", "acceptance"):
        if k in obj and not _is_strs(obj[k]):
            bad(k, "must be a list of texts")
    if "status" in obj and obj["status"] not in STATUSES:
        bad("status", f"must be one of {', '.join(STATUSES)}")
    if "source" in obj and obj["source"] not in SOURCES:
        bad("source", f"must be one of {', '.join(SOURCES)}")
    if "serves" in obj and not (isinstance(obj["serves"], str) and _SERVES.fullmatch(obj["serves"].strip())):
        bad("serves", "must be the number of a condition in docs/bootstrap-acceptance.md, such as B2.3")
    if "labels" in obj and not (isinstance(obj["labels"], list) and all(x in LABELS for x in obj["labels"])):
        bad("labels", f"must be a list, and may hold only {', '.join(LABELS)}")
    for k in ("title", "why"):
        if k in obj and not isinstance(obj[k], str):
            bad(k, "must be text")
    if "qa" in obj:
        qa = obj["qa"]
        if not isinstance(qa, list):
            bad("qa", "must be a list")
        else:
            for i, q in enumerate(qa, 1):
                if not isinstance(q, dict) or not _is_text(q.get("question")) or q.get("status") not in QA_STATUSES \
                        or not isinstance(q.get("answer", ""), str):
                    bad(f"qa entry {i}", f"needs a question, one of the statuses {', '.join(QA_STATUSES)}, and an answer that is text")
                elif q["status"] == "answered" and not _is_text(q.get("answer")):
                    out.append(f"qa entry {i} is marked as answered and has no answer")
    if "line" in obj and obj["line"] is not None:
        ln = obj["line"]
        if not isinstance(ln, dict) or not isinstance(ln.get("name", ""), str) \
                or not isinstance(ln.get("reason", ""), str):
            bad("line", "must be null or {name, reason}")
    for k, need in (("depends_on", "ref"), ("references", "ref")):
        if k in obj:
            v = obj[k]
            if not isinstance(v, list) or not all(isinstance(x, dict) and _is_text(x.get(need)) for x in v):
                bad(k, f"must be a list, and each entry needs a {need}")
    if isinstance(obj.get("depends_on"), list):
        for x in obj["depends_on"]:
            if isinstance(x, dict) and x.get("landed") not in (True, False, None):
                out.append("depends_on needs true, false or null for landed")
    if isinstance(obj.get("references"), list):
        for x in obj["references"]:
            if isinstance(x, dict) and not isinstance(x.get("content", ""), str):
                out.append("references needs text for content")
    return out


def load(path: str) -> dict:
    """Read an Order from a file; raise OrderError with the problems when it cannot be read or its form is wrong."""
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise OrderError(f"Cannot read the Order file {path}: {e}") from e
    problems = check_format(obj)
    if problems:
        raise OrderError("The Order is written wrong: " + "; ".join(problems))
    return obj


_ITEM_LINE = re.compile(r"^\s*-\s*#(\d+)\s")


def open_kernel_items(open_items_md: str) -> list:
    """planning/open-items.md 里带 kernel-line 标签、还没关闭的工作项编号（该文件列的都是未关闭的）。
    选活提 Kernel 单之前用它核对：非空就不再提，Kernel 改动只能一张一张换上（#676）。"""
    out = []
    for ln in open_items_md.splitlines():
        m = _ITEM_LINE.match(ln)
        if m and re.search(rf"标签：[^）)]*\b{KERNEL_LINE_LABEL}\b", ln):
            out.append(int(m.group(1)))
    return out


def known_lines() -> set:
    return {"default"}


def _has_line_break(s: str) -> bool:
    return any(ch in s for ch in _LINE_BREAKS)


def _title_why_reasons(obj: dict) -> list:
    """title、why 的检查：选活来源必填且非空；写了就查规则 2 到 4。"""
    out: list[Reason] = []
    picking = obj.get("source") == "picking"
    title, why = obj.get("title"), obj.get("why")
    if picking and not (isinstance(title, str) and title.strip()):
        out.append(Reason(NO_TITLE, "选活自提的单要写 title：做完以后对用 SIA 的人好在哪里，一句话、不超过 70 个字，结尾不要句号"))
    if picking and not (isinstance(why, str) and why.strip()):
        out.append(Reason(NO_WHY, "选活自提的单要写 why：今天哪里不行、对谁不行，记录里有次数就写次数，一段话、不超过 400 个字"))
    if isinstance(title, str):
        t = title.strip()
        if _has_line_break(title):
            out.append(Reason(TITLE_MULTILINE, "title 只能写一行，不能有换行：写做完以后对用 SIA 的人好在哪里"))
        if len(title) > MAX_TITLE:
            out.append(Reason(TITLE_TOO_LONG,
                              f"title 太长（{len(title)} 个字，最多 {MAX_TITLE} 个字）：删短到 {MAX_TITLE} 个字以内，写做完以后对用 SIA 的人好在哪里"))
        if t.endswith((".", "。")):
            out.append(Reason(TITLE_ENDS_FULL_STOP, "title 结尾不要句号（. 或 。）：写成一句不加句号的短语，写做完以后对用 SIA 的人好在哪里"))
        found = [c for c in TITLE_BAD_CHARS if c in title]
        if found:
            out.append(Reason(TITLE_BAD_CHAR,
                              f"title 里不能有这些字符：反引号、/、\\、_、#、(、)（出现了：{'、'.join(found)}）；用大白话写做完以后对用 SIA 的人好在哪里，文件和编号放进 deliverable"))
        m = _TITLE_DOT_ALNUM.search(title)
        if m:
            out.append(Reason(TITLE_DOT_IN_WORD,
                              f"title 里句号后面不能紧跟字母或数字（出现了：{title[m.start():m.start() + 8]}）：不要写文件名或版本号，用大白话写做完以后对用 SIA 的人好在哪里"))
        if "实测" in title:
            out.append(Reason(TITLE_HAS_EVIDENCE,
                              "title 里不能写“实测”：证据和编号放进 deliverable 或 references，title 写做完以后对用 SIA 的人好在哪里"))
    if isinstance(why, str):
        if _has_line_break(why):
            out.append(Reason(WHY_MULTILINE, "why 只能写一段，不能有换行：写今天哪里不行、对谁不行，记录里有次数就写次数"))
        if len(why) > MAX_WHY:
            out.append(Reason(WHY_TOO_LONG, f"why 太长（{len(why)} 个字，最多 {MAX_WHY} 个字）：删短到 {MAX_WHY} 个字以内，写今天哪里不行、对谁不行"))
    return out


def judge(obj, lines: set | None = None, goal: str | None = None, conditions: dict | None = None,
          real_only: set | None = None) -> Judgement:
    """给一份 Order 草稿，回答能不能派；不能派时列出每一条原因。lines：现有 Line 的键，不给就只有 default；
    goal、conditions：goal.md 全文、{条件编号: 是否作废}，不给就读仓库里的 docs。"""
    reasons: list[Reason] = []
    problems = check_format(obj)
    if problems:
        reasons.append(Reason(BAD_FORMAT, "The Order is written wrong: " + "; ".join(problems)))
    if not isinstance(obj, dict):
        return Judgement(False, tuple(reasons))
    known = known_lines() if lines is None else lines

    if not _is_text(obj.get("deliverable") if isinstance(obj.get("deliverable"), str) else ""):
        reasons.append(Reason(NO_DELIVERABLE, "没写要交什么"))
    elif len(obj["deliverable"].strip()) < MIN_DELIVERABLE:
        reasons.append(Reason(THIN_DELIVERABLE, f"要交什么太短（少于 {MIN_DELIVERABLE} 个字），写具体些"))
    acc = obj.get("acceptance")
    if not (_is_strs(acc) and any(x.strip() for x in acc)):
        reasons.append(Reason(NO_ACCEPTANCE, "验收条件缺失：没写怎么算做成"))
    else:
        for x in acc:
            if x.strip() and len(x.strip()) < MIN_ACCEPTANCE:
                reasons.append(Reason(THIN_ACCEPTANCE,
                                      f"验收条件“{x.strip()}”太短（少于 {MIN_ACCEPTANCE} 个字），写成能观察到的结果"))

    if obj.get("status") == "blocked":
        reasons.append(Reason(STATUS_BLOCKED, "状态是 blocked：草稿自己标明被卡住了，不能派"))
    if obj.get("source") == "picking":
        if obj.get("status") == "ready":
            reasons.append(Reason(PICKING_NOT_DRAFT, "选活 Run 自提的单只能写 draft，不能写 ready（批准由决定方做）"))
        rr = obj.get("raw_request")
        if not (isinstance(rr, str) and _GOAL_ITEM.search(rr)):
            reasons.append(Reason(NO_GOAL_REF, "选活自提的单，raw_request 要写“选活 Run 自提：goal.md 第三节第 2 条”（或“goal.md 附录第 2 条”）这样的格式，条号紧跟在 goal.md 后，再照抄那一条原文；“三.2”“§3”、只写“附录”不带条号都不认"))
        elif isinstance(rr, str):
            prob = _goal_text_problem(rr, goal_items(goal))
            if prob:
                reasons.append(Reason(GOAL_TEXT_MISMATCH, prob + "（条号后面要照抄原文，去掉空白后比较）"))
        serves = obj.get("serves")
        known_c = acceptance_conditions() if conditions is None else conditions
        if not isinstance(serves, str) or not serves.strip():
            reasons.append(Reason(NO_SERVES, "选活自提的单要写 serves：让 docs/bootstrap-acceptance.md 里哪个条件变化（如 B2.3）"))
        elif serves.strip() not in known_c:
            reasons.append(Reason(NO_SERVES, f"serves 写的“{serves.strip()}”在 docs/bootstrap-acceptance.md 里不存在"))
        elif known_c[serves.strip()]:
            reasons.append(Reason(SERVES_VOID, f"serves 写的 {serves.strip()} 已作废，不能再服务它；改写现行条件的编号"))
        elif serves.strip() in (real_run_only_conditions() if real_only is None else real_only):
            if serves.strip() != SECOND_CLASS_SERVES:
                reasons.append(Reason(REAL_ONLY_NOT_B28, f"serves 写的 {serves.strip()} 只能靠真实运行满足，选活的单不为“让它变满足”提；攒着的真实改进（第二类单）只认 {SECOND_CLASS_SERVES}"))
            else:
                rl = obj.get("references") if isinstance(obj.get("references"), list) else []
                if not any(isinstance(r, dict) and isinstance(r.get("ref"), str)
                           and re.fullmatch(r"#\d+", _norm_ref(r["ref"])) and _is_text(r.get("content")) for r in rl):
                    reasons.append(Reason(NO_PICKED_REFERENCE, "第二类单要抄进所取的攒着的工作项：references 里至少要有一条带 #编号 的引用（含标题和正文要点）"))
                elif not any(isinstance(r, dict) and isinstance(r.get("ref"), str)
                             and re.fullmatch(r"#\d+", _norm_ref(r["ref"])) and isinstance(r.get("content"), str)
                             and _PRIORITY_LEAD.match(r["content"].strip()) for r in rl):
                    reasons.append(Reason(NO_PRIORITY, "第二类单要写明所取工作项的优先级：references 里带 #编号 的条目，至少有一条内容以“（p0）”“（p1）”或“（p2）”开头"))
        oos = obj.get("out_of_scope")
        if not (isinstance(oos, list) and any(isinstance(x, str) and x.strip() for x in oos)):
            reasons.append(Reason(EMPTY_OUT_OF_SCOPE, "选活自提的单 out_of_scope 不能为空：写明不在本项内的是什么"))

    reasons += _title_why_reasons(obj)

    if obj.get("source") == "picking" and isinstance(obj.get("labels"), list) and KERNEL_LINE_LABEL in obj["labels"]:
        # 选活读不到 Kernel 代码：deliverable、acceptance 只写行为和可观察的验收，不写改哪个文件
        parts = [obj.get("deliverable")]
        parts += obj["acceptance"] if _is_strs(obj.get("acceptance")) else []
        hit = [m.group(0) for p in parts if isinstance(p, str) for m in _FILE_LIKE.finditer(p)]
        if hit:
            reasons.append(Reason(NO_KERNEL_FILES, f"kernel-line 草稿只写要达到的行为和可观察的验收，不写改哪个文件（选活读不到 Kernel 代码）；写到了：{'、'.join(hit[:3])}"))

    for q in obj.get("qa") if isinstance(obj.get("qa"), list) else []:
        if isinstance(q, dict) and q.get("status") == "pending":
            reasons.append(Reason(PENDING_QUESTION, f"有待答问题：{q.get('question', '')}"))

    # 引用了别的工作项（#编号），却没把内容抄进来：动手方读不到那张单
    refs = obj.get("references") if isinstance(obj.get("references"), list) else []
    refs = [r for r in refs if isinstance(r, dict) and isinstance(r.get("ref"), str)]
    copied = {_norm_ref(r["ref"]) for r in refs if _is_text(r.get("content"))}
    for r in refs:
        if _is_text(r.get("content")) and len(r["content"].strip()) < MIN_REF_CONTENT:
            reasons.append(Reason(PLACEHOLDER_REFERENCE,
                                  f"引用 {r['ref']} 的内容太短（少于 {MIN_REF_CONTENT} 个字），像占位，请真的抄进来"))
    mentioned: list[str] = []
    texts = [obj.get("raw_request"), obj.get("deliverable"), obj.get("title"), obj.get("why")]
    if isinstance(obj.get("line"), dict):
        texts.append(obj["line"].get("reason"))
    for d in obj.get("depends_on") if isinstance(obj.get("depends_on"), list) else []:
        if isinstance(d, dict):
            texts.append(d.get("evidence"))
    for k in ("out_of_scope", "acceptance"):
        v = obj.get(k)
        texts += v if isinstance(v, list) else []
    for q in obj.get("qa") if isinstance(obj.get("qa"), list) else []:
        if isinstance(q, dict):
            texts += [q.get("question"), q.get("answer")]
    for t in texts:
        for m in _REF.findall(t if isinstance(t, str) else ""):
            if m not in mentioned:
                mentioned.append(m)
    for r in refs:
        n = _norm_ref(r["ref"])
        if n not in mentioned:
            mentioned.append(n)
    for m in mentioned:
        if m not in copied:
            reasons.append(Reason(UNCOPIED_REFERENCE, f"引用了{m}，但没把它的内容抄进来（接单的站读不到那张单）"))

    deps = obj.get("depends_on") if isinstance(obj.get("depends_on"), list) else []
    for d in deps:
        if not isinstance(d, dict) or not isinstance(d.get("ref"), str):
            continue
        if d.get("landed") is None:
            reasons.append(Reason(DEPENDENCY_UNCONFIRMED, f"依赖 {d['ref']}，但没写明它是否已经换上"))
        elif d["landed"] is False:
            reasons.append(Reason(DEPENDENCY_NOT_LANDED, f"依赖 {d['ref']} 还没换上，先不能派"))

    ln = obj.get("line")
    if not isinstance(ln, dict) or not _is_text(ln.get("name")):
        reasons.append(Reason(NO_LINE, "没有合适的 Line：没选 Line（能力缺口要如实显示）"))
    elif ln["name"].strip() not in known:
        reasons.append(Reason(NO_LINE, f"没有合适的 Line：选的“{ln['name']}”不在现有的 Line 里（现有：{'、'.join(sorted(known))}）"))
    elif not _is_text(ln.get("reason")):
        reasons.append(Reason(NO_LINE, f"选了 Line“{ln['name']}”但没写理由"))
    return Judgement(not reasons, tuple(reasons))


def main(argv: list | None = None) -> int:
    """Command line entry (run from the repository's top folder): python3 -m sia.order draft.json. Exit 0 when it can be dispatched, 3 when it cannot (each reason listed), 2 when the file cannot be read; exit 1 is Python failing to start (for example, module not found)."""
    import sys
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("Usage, in the repository's top folder: python3 -m sia.order <draft.json>", file=sys.stderr)
        return EXIT_UNREADABLE
    try:
        with open(args[0], encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError) as e:
        print(f"Cannot read the Order file {args[0]}: {e}", file=sys.stderr)
        return EXIT_UNREADABLE
    j = judge(obj)
    if j.ok:
        print(j.explain())
        return 0
    print(NOT_DISPATCHABLE_HEADER)
    for r in j.reasons:
        print(f"- [{r.code}] {r.text}")
    return EXIT_NOT_DISPATCHABLE


if __name__ == "__main__":
    raise SystemExit(main())
