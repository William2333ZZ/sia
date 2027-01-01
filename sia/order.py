"""Checks an Order draft and says whether it can be dispatched; it only judges and leaves dispatch to Intake. The fields of an Order and when each reason code appears are in docs/order-format.md. Part of SIA's own changeable part."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from sia.han import CJK

ROOT = Path(__file__).resolve().parents[1]
GOAL_PATH = ROOT / "docs" / "goal.md"
ACCEPTANCE_PATH = ROOT / "docs" / "bootstrap-acceptance.md"

STATUSES = ("draft", "ready", "blocked")
QA_STATUSES = ("answered", "inferred", "pending")
FIELDS = ("raw_request", "qa", "deliverable", "out_of_scope", "acceptance", "line", "depends_on", "references",
          "status")
OPTIONAL_FIELDS = ("source", "serves", "labels", "title", "why")
KERNEL_LINE_LABEL = "kernel-line"
LABELS = (KERNEL_LINE_LABEL,)  # The only label a draft may carry today (#676)
MAX_TITLE = 70  # characters
MAX_WHY = 400  # characters
TITLE_BAD_CHARS = ("`", "/", "\\", "_", "#", "(", ")")
_TITLE_DOT_ALNUM = re.compile(r"[.。](?=[^\W_])")  # A full stop followed by a letter or digit (Unicode letters count)
_LINE_BREAKS = ("\n", "\r", "\v", "\f", "\x85", "\u2028", "\u2029")
NO_KERNEL_FILES = "kernel_names_file"  # A kernel-line draft names the file to change: a picking Run cannot read Kernel code, so it states behavior and acceptance only
# The shape of a file path: a path with a directory, or a file name with a common code or config suffix
# Boundaries are ASCII only: Han characters count as \w, so a path between Han characters would slip through
_FILE_LIKE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+\.[A-Za-z0-9_]{1,5}"
    r"|[A-Za-z0-9_-]+\.(?:py|json|md|sh|toml|ya?ml|txt))(?![A-Za-z0-9_])"
)
SOURCES = ("requester", "picking")
MIN_DELIVERABLE = 10  # characters
MIN_ACCEPTANCE = 6  # characters, each item
MIN_REF_CONTENT = 10  # characters

# Reason codes for a draft that cannot be dispatched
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
NO_SERVES = "no_serves"
SERVES_VOID = "serves_void"
EMPTY_OUT_OF_SCOPE = "empty_out_of_scope"
GOAL_TEXT_MISMATCH = "goal_text_mismatch"
REAL_ONLY_NOT_B28 = "real_only_not_b28"
NO_PICKED_REFERENCE = "no_picked_reference"
NO_PRIORITY = "no_priority"
SECOND_CLASS_SERVES = "B2.8"
NO_TITLE = "no_title"
NO_WHY = "no_why"
TITLE_MULTILINE = "title_multiline"
TITLE_TOO_LONG = "title_too_long"
TITLE_ENDS_FULL_STOP = "title_ends_full_stop"
TITLE_BAD_CHAR = "title_bad_char"
TITLE_DOT_IN_WORD = "title_dot_in_word"
TITLE_HAS_EVIDENCE = "title_has_evidence"
WHY_MULTILINE = "why_multiline"
WHY_TOO_LONG = "why_too_long"
BAD_FORMAT = "bad_format"

# Command line exit codes: Python itself does not use 3 (a missing module or unreadable script is 1 or 2), so 3 can only mean "cannot be dispatched"
EXIT_OK = 0
EXIT_UNREADABLE = 2
EXIT_NOT_DISPATCHABLE = 3
NOT_DISPATCHABLE_HEADER = "It cannot be dispatched yet:"

_REF = re.compile(r"#\d+")
_NUM = r"[一二三四五六七八九十0-9]+"
# Only accepts the item reference right after goal.md, not an incidental item mention in the text
_GOAL_ITEM = re.compile(
    rf"goal\.md(?:"
    rf"\s*(?P<zh_where>第\s*(?P<zh_sec>{_NUM})\s*节|附录)\s*第\s*(?P<zh_nums>{_NUM}(?:\s*[、，,]\s*{_NUM})*)\s*条"
    rf"|\s+(?P<en_where>section\s+(?P<en_sec>\d+)|appendix)\s+items?\s+(?P<en_nums>\d+(?:\s*[、，,]\s*\d+)*)"
    rf")"
)
_SERVES = re.compile(r"B\d+\.\d+")
_PRIORITY_LEAD = re.compile(r"(?:（p[012]）|\(p[012]\))")  # Priority at the start of an item's content, such as a p1 in brackets before #452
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
    """The items of goal.md that can be cited: {(section number, item number) or ("appendix", item number): text}.
    A section item takes the numbered item "M. text" (text without the number) in that section ("## <number>...");
    an appendix item takes the heading text of "### M. title" in the appendix.
    When a numbered item is folded over several lines, the non-blank lines that follow it join its text (until a blank
    line, a heading, a list or the next item)."""
    if text is None:
        text = GOAL_PATH.read_text(encoding="utf-8")
    out: dict = {}
    sec = None
    cur = None  # Key of the item being continued: lines after an item folded over several lines are appended to its text
    for ln in text.splitlines():
        if cur is not None:
            st = ln.strip()
            if st and not re.match(r"(#|[-*+>|]\s|\d+\.\s)", st):
                out[cur] += " " + st
                continue
            cur = None
        if ln.startswith("## "):
            if ln.startswith("## 附录") or re.match(r"##\s+Appendix\b", ln):
                sec = "附录"
            else:
                h = re.match(r"##\s+(?:(?P<cn>\S+?)、|(?P<en>\d+)\.[ \t])", ln)
                sec = _num(h.group("cn") or h.group("en")) if h else None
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


def _quote_if_cjk(text) -> str:
    """Quote a source value that holds Chinese signs; any other value, including a malformed one, is shown as text."""
    s = text if isinstance(text, str) else str(text)
    return f"“{s}”" if CJK.search(s) else s


def _goal_text_problem(raw: str, items: dict):
    """Whether the text of each item cited in raw_request follows the citation (compared with whitespace removed). Returns a problem text, or None."""
    flat = _nospace(raw)
    for m in _GOAL_ITEM.finditer(raw):
        if m.group("zh_where") is not None:
            sec = "附录" if m.group("zh_where") == "附录" else _num(m.group("zh_sec"))
            nums = re.split(r"[、，,]", m.group("zh_nums"))
        else:
            sec = "附录" if m.group("en_where") == "appendix" else int(m.group("en_sec"))
            nums = re.split(r"[、，,]", m.group("en_nums"))
        for n in nums:
            key = (sec, _num(n))
            if key not in items:
                return f"goal.md has no item {_quote_if_cjk(n.strip())} named in “{m.group(0)}”"
            if _nospace(items[key]) not in flat:
                return f"raw_request does not copy the text of goal.md item {_quote_if_cjk(n.strip())}: “{items[key]}”"
    return None


def acceptance_conditions(text: str | None = None) -> dict:
    """The conditions in docs/bootstrap-acceptance.md: {ID: whether void}. A void title is recognised by the same rule as in sia/bootstrap_check.py."""
    from sia.bootstrap_check import is_void_title
    if text is None:
        text = ACCEPTANCE_PATH.read_text(encoding="utf-8")
    return {m.group(1): is_void_title(m.group(2))
            for m in re.finditer(r"^- \*\*(B\d+\.\d+) ([^*]*)\*\*", text, re.MULTILINE)}


_REAL_ONLY_HEADINGS = ("## 只能靠真实运行满足的条件", "## Conditions that only a real run can meet")


def real_run_only_conditions(text: str | None = None) -> set:
    """The B IDs listed in the "conditions that only a real run can satisfy" section of the acceptance list (read from the list, not hard-coded)."""
    if text is None:
        text = ACCEPTANCE_PATH.read_text(encoding="utf-8")
    starts = [i for i in (text.find(h) for h in _REAL_ONLY_HEADINGS) if i != -1]
    if not starts:
        return set()
    sec = text[min(starts):].partition("\n## ")[0]
    return set(_SERVES.findall(sec))


def _norm_ref(ref: str) -> str:
    """Both "10" and " #10 " become "#10"; a value that is not a number is stripped as it is."""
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
    out += [f"{_quote_if_cjk(k)} is not a field of an Order" for k in sorted(set(obj) - set(FIELDS) - set(OPTIONAL_FIELDS))]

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
        raise OrderError(f"Cannot read the Order file {_quote_if_cjk(path)}: {_quote_if_cjk(str(e))}") from e
    problems = check_format(obj)
    if problems:
        raise OrderError("The Order is written wrong: " + "; ".join(problems))
    return obj


_ITEM_LINE = re.compile(r"^\s*-\s*#(\d+)\s")


def open_kernel_items(open_items_md: str) -> list:
    """Numbers of the open work items in planning/open-items.md that have the kernel-line label (that file lists only open items).
    A picking Run checks this before filing a Kernel Order: when it is not empty it files no more, as Kernel changes
    go in one at a time (#676)."""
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
    """Checks on title and why: required and non-blank for a picking source; when given, rules 2 to 4 are checked."""
    out: list[Reason] = []
    picking = obj.get("source") == "picking"
    title, why = obj.get("title"), obj.get("why")
    if picking and not (isinstance(title, str) and title.strip()):
        out.append(Reason(NO_TITLE, "A picking Run's draft needs a title: one sentence, at most 70 characters, ending without a full stop, saying what gets better for people using SIA after the work"))
    if picking and not (isinstance(why, str) and why.strip()):
        out.append(Reason(NO_WHY, "A picking Run's draft needs a why: one paragraph, at most 400 characters, saying what is wrong today and for whom, with counts when records have them"))
    if isinstance(title, str):
        t = title.strip()
        if _has_line_break(title):
            out.append(Reason(TITLE_MULTILINE, "title must be one line without line breaks: say what gets better for people using SIA after the work"))
        if len(title) > MAX_TITLE:
            out.append(Reason(TITLE_TOO_LONG,
                              f"title is too long ({len(title)} characters, at most {MAX_TITLE}): shorten it to at most {MAX_TITLE} characters, saying what gets better for people using SIA after the work"))
        if t.endswith((".", "。")):
            out.append(Reason(TITLE_ENDS_FULL_STOP, "title must not end with a full stop (a period or a Chinese full stop): write one phrase without a final full stop saying what gets better for people using SIA after the work"))
        found = [c for c in TITLE_BAD_CHARS if c in title]
        if found:
            out.append(Reason(TITLE_BAD_CHAR,
                              f"title must not contain these characters: backtick, /, \\, _, #, (, ) (found: {', '.join(found)}); use plain words to say what gets better for people using SIA after the work, and put files and item numbers in deliverable"))
        m = _TITLE_DOT_ALNUM.search(title)
        if m:
            out.append(Reason(TITLE_DOT_IN_WORD,
                              f"title must not have a letter or digit right after a full stop (found: “{title[m.start():m.start() + 8]}”): do not write file names or version numbers, and say in plain words what gets better for people using SIA after the work"))
        if "实测" in title:
            out.append(Reason(TITLE_HAS_EVIDENCE,
                              "title must not contain the evidence marker shown in docs/order-format.md: put evidence and item numbers in deliverable or references, and say in title what gets better for people using SIA after the work"))
    if isinstance(why, str):
        if _has_line_break(why):
            out.append(Reason(WHY_MULTILINE, "why must be one paragraph without line breaks: say what is wrong today and for whom, with counts when records have them"))
        if len(why) > MAX_WHY:
            out.append(Reason(WHY_TOO_LONG, f"why is too long ({len(why)} characters, at most {MAX_WHY}): shorten it to at most {MAX_WHY} characters, saying what is wrong today and for whom"))
    return out


def judge(obj, lines: set | None = None, goal: str | None = None, conditions: dict | None = None,
          real_only: set | None = None) -> Judgement:
    """Given an Order draft, answers whether it can be dispatched; when it cannot, lists every reason. lines: the keys
    of the existing Lines, only default when not given; goal and conditions: the full text of goal.md and
    {condition ID: whether void}; when not given, the docs in the repository are read."""
    reasons: list[Reason] = []
    problems = check_format(obj)
    if problems:
        reasons.append(Reason(BAD_FORMAT, "The Order is written wrong: " + "; ".join(problems)))
    if not isinstance(obj, dict):
        return Judgement(False, tuple(reasons))
    known = known_lines() if lines is None else lines

    if not _is_text(obj.get("deliverable") if isinstance(obj.get("deliverable"), str) else ""):
        reasons.append(Reason(NO_DELIVERABLE, "What to deliver is not written"))
    elif len(obj["deliverable"].strip()) < MIN_DELIVERABLE:
        reasons.append(Reason(THIN_DELIVERABLE, f"What to deliver is too short (under {MIN_DELIVERABLE} characters); write it more specifically"))
    acc = obj.get("acceptance")
    if not (_is_strs(acc) and any(x.strip() for x in acc)):
        reasons.append(Reason(NO_ACCEPTANCE, "Acceptance conditions are missing: how to tell the work is done is not written"))
    else:
        for x in acc:
            if x.strip() and len(x.strip()) < MIN_ACCEPTANCE:
                reasons.append(Reason(THIN_ACCEPTANCE,
                                      f"Acceptance condition “{x.strip()}” is too short (under {MIN_ACCEPTANCE} characters); write a result someone can observe"))

    if obj.get("status") == "blocked":
        reasons.append(Reason(STATUS_BLOCKED, "status is blocked: the draft says it is stuck, so it cannot be dispatched"))
    if obj.get("source") == "picking":
        if obj.get("status") == "ready":
            reasons.append(Reason(PICKING_NOT_DRAFT, "A picking Run's draft must have status draft, not ready (the decision maker approves)"))
        rr = obj.get("raw_request")
        if not (isinstance(rr, str) and _GOAL_ITEM.search(rr)):
            reasons.append(Reason(NO_GOAL_REF, "A picking Run's draft must write raw_request in the fixed form shown in docs/order-format.md: the goal.md item reference directly after goal.md, then the item's text copied verbatim; short forms such as 3.2 or §3, and a bare appendix reference without an item number, are not accepted"))
        elif isinstance(rr, str):
            prob = _goal_text_problem(rr, goal_items(goal))
            if prob:
                reasons.append(Reason(GOAL_TEXT_MISMATCH, prob + " (copy the item's text after the reference; whitespace is ignored when comparing)"))
        serves = obj.get("serves")
        known_c = acceptance_conditions() if conditions is None else conditions
        if not isinstance(serves, str) or not serves.strip():
            reasons.append(Reason(NO_SERVES, "A picking Run's draft needs serves: which condition in docs/bootstrap-acceptance.md it changes (such as B2.3)"))
        elif serves.strip() not in known_c:
            reasons.append(Reason(NO_SERVES, f"serves says “{serves.strip()}”, which is not in docs/bootstrap-acceptance.md"))
        elif known_c[serves.strip()]:
            reasons.append(Reason(SERVES_VOID, f"serves says {_quote_if_cjk(serves.strip())}, which is void and can no longer be served; name a current condition"))
        elif serves.strip() in (real_run_only_conditions() if real_only is None else real_only):
            if serves.strip() != SECOND_CLASS_SERVES:
                reasons.append(Reason(REAL_ONLY_NOT_B28, f"serves says {_quote_if_cjk(serves.strip())}, which only a real run can meet; a picking draft is not raised to make it met, and a stored real improvement (second-class Order) only accepts {SECOND_CLASS_SERVES}"))
            else:
                rl = obj.get("references") if isinstance(obj.get("references"), list) else []
                if not any(isinstance(r, dict) and isinstance(r.get("ref"), str)
                           and re.fullmatch(r"#\d+", _norm_ref(r["ref"])) and _is_text(r.get("content")) for r in rl):
                    reasons.append(Reason(NO_PICKED_REFERENCE, "A second-class Order must copy in the stored work item it picks: references needs at least one item with a #number reference (its title and main points)"))
                elif not any(isinstance(r, dict) and isinstance(r.get("ref"), str)
                             and re.fullmatch(r"#\d+", _norm_ref(r["ref"])) and isinstance(r.get("content"), str)
                             and _PRIORITY_LEAD.match(r["content"].strip()) for r in rl):
                    reasons.append(Reason(NO_PRIORITY, "A second-class Order must state the priority of the picked item: at least one reference with a #number must have content starting with a priority marker such as (p0), (p1) or (p2)"))
        oos = obj.get("out_of_scope")
        if not (isinstance(oos, list) and any(isinstance(x, str) and x.strip() for x in oos)):
            reasons.append(Reason(EMPTY_OUT_OF_SCOPE, "A picking Run's draft must not leave out_of_scope empty: say what is not included"))

    reasons += _title_why_reasons(obj)

    if obj.get("source") == "picking" and isinstance(obj.get("labels"), list) and KERNEL_LINE_LABEL in obj["labels"]:
        # A picking Run cannot read Kernel code: deliverable and acceptance state behavior and observable acceptance only, never the file to change
        parts = [obj.get("deliverable")]
        parts += obj["acceptance"] if _is_strs(obj.get("acceptance")) else []
        hit = [m.group(0) for p in parts if isinstance(p, str) for m in _FILE_LIKE.finditer(p)]
        if hit:
            reasons.append(Reason(NO_KERNEL_FILES, f"A kernel-line draft states only the behavior wanted and observable acceptance, never which file to change (a picking Run cannot read Kernel code); it names: {', '.join(_quote_if_cjk(x) for x in hit[:3])}"))

    for q in obj.get("qa") if isinstance(obj.get("qa"), list) else []:
        if isinstance(q, dict) and q.get("status") == "pending":
            question = q.get("question", "")
            reasons.append(Reason(PENDING_QUESTION, f"There is a question waiting for an answer: {_quote_if_cjk(question)}"))

    # Another work item is cited but its content is not copied in: the Station that takes the Order cannot read that item
    refs = obj.get("references") if isinstance(obj.get("references"), list) else []
    refs = [r for r in refs if isinstance(r, dict) and isinstance(r.get("ref"), str)]
    copied = {_norm_ref(r["ref"]) for r in refs if _is_text(r.get("content"))}
    for r in refs:
        if _is_text(r.get("content")) and len(r["content"].strip()) < MIN_REF_CONTENT:
            reasons.append(Reason(PLACEHOLDER_REFERENCE,
                                  f"The content of reference {_quote_if_cjk(r['ref'])} is too short (under {MIN_REF_CONTENT} characters) and looks like a placeholder; copy it in for real"))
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
            reasons.append(Reason(UNCOPIED_REFERENCE, f"{_quote_if_cjk(m)} is cited, but its content is not copied in (the Station that takes the Order cannot read that work item)"))

    deps = obj.get("depends_on") if isinstance(obj.get("depends_on"), list) else []
    for d in deps:
        if not isinstance(d, dict) or not isinstance(d.get("ref"), str):
            continue
        if d.get("landed") is None:
            reasons.append(Reason(DEPENDENCY_UNCONFIRMED, f"Depends on {_quote_if_cjk(d['ref'])}, but whether it has landed is not stated"))
        elif d["landed"] is False:
            reasons.append(Reason(DEPENDENCY_NOT_LANDED, f"Depends on {_quote_if_cjk(d['ref'])}, which has not landed yet; it cannot be dispatched yet"))

    ln = obj.get("line")
    if not isinstance(ln, dict) or not _is_text(ln.get("name")):
        reasons.append(Reason(NO_LINE, "No suitable Line: no Line chosen (a capability gap must be shown as it is)"))
    elif ln["name"].strip() not in known:
        reasons.append(Reason(NO_LINE, f"No suitable Line: the chosen “{ln['name']}” is not among the existing Lines (existing: {', '.join(_quote_if_cjk(x) for x in sorted(known))})"))
    elif not _is_text(ln.get("reason")):
        reasons.append(Reason(NO_LINE, f"Line “{ln['name']}” is chosen but no reason is given"))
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
        print(f"Cannot read the Order file {_quote_if_cjk(args[0])}: {_quote_if_cjk(str(e))}", file=sys.stderr)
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
