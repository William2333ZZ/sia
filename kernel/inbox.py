"""What `sia inbox` says about each thing that waits for a person (protected Kernel). Its texts are made here.

A record in the inbox keeps a request as it was made. Picking, the keeper and older Kernels read that form, so nothing
here rewrites it: this file reads a record and says in plain words what it asks. That is why an item an older Kernel
recorded reads as well as a new one. A record that cannot be read is shown as it is, and holds up no other.

There are two voices, and they never mix. The Kernel's words stand bare. An agent's are marked in one of two ways:
- in lines of their own, each of which starts with "│ ". A long line is one line here and for a program. In a terminal
  it becomes rows, and wrapped() starts each of them with the mark;
- inside a line of the Kernel's, such as a title, between “ and ”, with no such mark left in the words themselves.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from itertools import groupby

from kernel import decision, desks, keeper, kernel_line, order_drafts, picking, step, triage
from kernel.records import brief

TITLE_CHARS = 300   # a title is whole; this only stops a page of text without a full stop
SHORT_TITLE = 30    # a first sentence shorter than this ("Question.") takes the next one along
MAX_BLANKS = 16     # columns; more than any list or code in an Order needs
MAX_STACKED = 8     # accents on one letter; more than any written language needs
MARK, GOES_ON = "│ ", "↳ "  # what starts a row of an agent's line, and a row that goes on a line of the Kernel's
BY_AGENT = "The text with a border is an agent's words, not the Kernel's."
FIXED = "the Order's text is fixed as it stands here, with your note if you add one, and SIA works on it when its turn comes."
STARTS_ONLY = "That yes only starts the work: the finished change needs another approval before SIA uses it (`sia kernel-pending` shows it)."
NOT_CARRIED_OUT = "As this home is set now, with one Run at a time (parallel_attempts 1), your answer is kept but not carried out."
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)|[\u3002\uff01\uff1f]")
_ORDER_LINE = re.compile(r"([\w.-]*#\d+) (.*)")
_CHANGED_TO = "\n\nAfter the change:\n"
_HANDED_ORDER = re.compile(r'#(\d+) "(.*)" is yours to decide: (.*)')  # as the keeper hands up an Order (keeper.settle_order)
# Every double quote mark, those that only look like one, and two single ones side by side.
_QUOTE_MARKS = re.compile("[\"\u201c-\u201f\u2033\u2036\u275d\u275e\u301d-\u301f\uff02\u02ba\u02ee\u05f4]|['`\u2018\u2019\u2032]{2,}")

# The reasons the Kernel records for asking a person (kernel/picking.py, kernel/keeper.py), and what each one means.
# {0} is what the reason names. Who may approve is not said here: it can change after the record was made (_proposed).
_HANDED_UP = r"^(?:Only a person may decide[^:]*: )?"
_CHANGES_KERNEL = re.compile(rf"{_HANDED_UP}(?:its draft carries the label kernel-line|(?:It|#\d+) is an Order that changes the Kernel)")
_REASONS = (
    (_CHANGES_KERNEL, "It changes the Kernel, the protected part of SIA that holds its limits and its checks."),
    (re.compile(r"^auto-approval is not on "), "An Order that SIA proposes needs a yes before the work starts."),
    (re.compile(r"^(\d+) were auto-approved this round already"),
     "SIA approved {0} Orders by itself in that round already, the most it may."),
    (re.compile(r"^it mentions the Kernel \((.*)\): auto-approval "),
     "It mentions the Kernel ({0}), and such an Order needs somebody's judgement."),
    (re.compile(rf"{_HANDED_UP}it takes the ['\"]?(.*?)['\"]? Line \("), "It goes to the {0} Line, not to the default one."),
)
_SCREENED = re.compile(rf"{_HANDED_UP}[Tt]he Kernel judged by content that (?:this Order|it) involves: (.*?)(?:; a person must approve it)?$")
_PICKING_ASKS = {
    "needs_kernel": ("Answer this request about the Kernel?", "says it needs this from the Kernel, which agents may not change by themselves."),
    "needs_decision": ("Answer this question?", "needs you to choose."),
    "needs_backfill": ("Add the missing evidence for this condition?", "cannot find the evidence for this condition of SIA's checklist."),
}


@dataclass(frozen=True)
class Home:
    """What is true of an item in this home and not in every one."""
    keeper_may: bool = False  # the keeper may still answer it
    goes_on: str = ""         # who carries the Run that waits for it on
    carried_out: bool = True  # an answer to picking is carried out


@dataclass(frozen=True)
class Shown:
    """One thing that waits, as a person reads it: the title, why it is here, what each answer does, then everything else."""
    title: str
    why: str
    answers: tuple[str, ...]
    full: str

    @property
    def below(self) -> str:
        return "\n".join([f"Why you are asked: {self.why}", *self.answers, "", self.full])


# ====================================================================== the inbox, for a program and printed

def records(k, dm) -> dict:
    """What waits, for a program: each part of an item on its own. A question's text starts with its title, as a program
    that lists the questions shows that line. In a field of one line, an agent's words are between “ and ”. "marked" says
    that each line of an agent's in the text starts with the mark: an agent can write "│ " too, and in the inbox of an
    older Kernel it means nothing. It is written here, never read from a record."""
    return {"items": _each(dm.open_items(), lambda i: _item(k, i), _lost_item),
            "decided": _each(dm.decided()[-10:], _decided, _lost_decision),
            "handed_up": _each(keeper.open_escalations(k), _handed_up, _lost_matter),
            "approved_past_screen": _each(keeper.approved_past_screen(k)[-10:], _past_screen, _lost_approval)}


def text(k, dm) -> str:
    """What `sia inbox` prints: records(), with the command that answers each item."""
    got = records(k, dm)
    return "\n\n".join(x for x in (
        dm.no_inbox or _print_items(got["items"], got["decided"]), _print_handed_up(got["handed_up"]),
        _print_past_screen(got["approved_past_screen"], len(keeper.approved_past_screen(k)))) if x)


def title(item: dict) -> str:
    """The title alone, for a list of what waits."""
    try:
        return shown(item).title
    except Exception:
        return _lost("Item", item)[0]


def _each(of: list, make, lost) -> list[dict]:
    """make(record) for each. A damaged record, in whatever way, gives lost(record) and holds up none of the others."""
    out = []
    for record in of:
        try:
            out.append(make(record))
        except Exception:
            out.append(lost(record))
    return out


def _item(k, item: dict) -> dict:
    run = _run(k, item)
    try:
        return _record(k, item, run)
    except Exception:  # the damage may be in the Run's record alone: without it an item says less, never something else
        return _record(k, item, None)


def _record(k, item: dict, run: dict | None) -> dict:
    here = Home(keeper.may_answer(k, item, run), step.goes_on(k, f"once {_run_name(item)} has all its answers"),
                k.config.raw().get("parallel_attempts", 1) not in (None, 1))
    it, asked = shown(item, run, here), item["kind"] == "question"
    return {"number": item["number"], "kind": item["kind"], "approval": None if asked else _approval(item)[0],
            "run": item.get("attempt"), "order": _order(item, run), "about": _asked_about(item, run) if asked else it.title,
            "text": f"{it.title}\n{it.below}" if asked else it.below, "triage": _one_line(item.get("triage_note") or ""), "marked": True}


def _decided(r: dict) -> dict:
    return {"number": r["number"], "order": triage.issue_text(r) or None, "run": r["attempt"],
            "decision": _said(r["proposal"]["decision_text"]), "about": _decided_about(r), "rule": _said(r["proposal"]["rule"])}


def _handed_up(x: dict) -> dict:
    return {"number": x["number"], "at": str(x.get("at") or ""), "by": keeper.KIND if x.get("by") == keeper.KIND else "kernel",
            "text": matter(x), "marked": True}


def _past_screen(e: dict) -> dict:
    return {"order": f"#{e['target']}", "title": _said(keeper.clean(e.get("title", ""), 80)), "round": e.get("round"), "hits": [
        {"kind": order_drafts.KIND_EN.get(r.get("category"), "?"), "text": _said(keeper.clean(r.get("sentence", ""), 160))} for r in e["screen"]]}


def _lost(what: str, record) -> tuple[str, str]:
    """(what to call a record that cannot be read, all of it as it is)."""
    number = record.get("number") if isinstance(record, dict) else None
    return (f"{what} {number} could not be read" if number is not None else f"{what} without a number could not be read",
            quoted(json.dumps(record, ensure_ascii=False, indent=1, default=str)))


def _number_of(record) -> int:
    n = record.get("number") if isinstance(record, dict) else None
    return n if isinstance(n, int) else 0


def _lost_item(item: dict) -> dict:
    name, whole = _lost("Item", item)
    asked, run = item.get("kind") == "question", item.get("attempt")
    it = Shown(name, "Its record is damaged, so SIA cannot say what it asks.",
               ("Do not answer it unless you can tell from the record what it asks.",), f"The record. {BY_AGENT}\n{whole}")
    return {"number": _number_of(item), "kind": "question" if asked else "approval", "approval": None if asked else "other",
            "run": run if isinstance(run, str) else None, "order": None, "about": "" if asked else name,
            "text": f"{name}\n{it.below}" if asked else it.below, "triage": "", "marked": True}


def _lost_decision(r) -> dict:
    return {"number": _number_of(r), "order": None, "run": None, "decision": _lost("Decision", r)[0],
            "about": _said(json.dumps(r, ensure_ascii=False, default=str)), "rule": ""}


def _lost_matter(x) -> dict:
    return {"number": _number_of(x), "at": "", "by": "kernel", "text": "\n".join(_lost("Matter", x)), "marked": True}


def _lost_approval(e) -> dict:
    return {"order": "An approval that could not be read", "title": _said(json.dumps(e, ensure_ascii=False, default=str)), "round": None, "hits": []}


def _print_items(items: list[dict], decided: list[dict]) -> str:
    """The items that wait, and what the triage agent decided itself."""
    lines = [f"{len(items)} item{'s wait' if len(items) > 1 else ' waits'} for you:", ""] if items else \
        ["Nothing is waiting for your answer or approval."]
    for i in items:
        n, asked = i["number"], i["kind"] == "question"
        lines += [f"[Item {n}] " + (i["text"] if asked else f"{i['about']}\n{i['text']}")]
        if i["triage"]:
            lines += ["", "What the triage agent, which gives a first opinion, says:", quoted(i["triage"])]
        lines += [f'Answer: sia answer {n} "your answer"' if asked else
                  f'Accept: sia accept {n} ["note"]; reject: sia reject {n} "reason"', ""]
    if decided:
        lines += ["", f"Decided directly by the triage agent (the latest {len(decided)}; if you disagree, change it: "
                      'sia overrule <number> "reason"):']
        lines += [f"[triage {r['number']}] {r['order'] + ' ' if r['order'] else ''}{r['decision']}: {r['about']}"
                  + (f" (Run {r['run']}; {r['rule']})" if r["run"] else "") for r in decided]
    return "\n".join(lines).rstrip()


def _print_handed_up(held: list[dict]) -> str:
    """What the keeper, or the Kernel, handed up and nobody has read yet (ADR-0026)."""
    lines = [f"Matters handed up to you ({len(held)}, please look):"] if held else []
    for x in held:
        lines += ["", f"[keeper {x['number']}] {x['text']}",
                  f"Handed up {x['at']}. When you have read it: sia keeper read {x['number']} (or sia keeper read all)"]
    return "\n".join(lines)


def _print_past_screen(past: list[dict], total: int) -> str:
    """What the keeper approved past word screen hits (ADR-0040): the latest 10 such Orders, each hit's category and the
    sentence it judged a mention, and how to undo one."""
    if not past:
        return ""
    lines = [f"Orders the keeper approved past word screen hits (keeper.screen agent; {total} in all, the latest "
             "10). It judged each hit below a mention, not a request. If one was a request, "
             + keeper.UNDO["approve"].removeprefix("If you disagree: ")]
    for e in past:
        lines += [f"{e['order']} {e['title']} (round {e['round']}):", *(f"  {h['kind']}: {h['text']}" for h in e["hits"])]
    return "\n".join(lines)


def matter(x: dict) -> str:
    """One matter that the keeper, or the Kernel, handed up for a person to look at (keeper.escalate)."""
    words, by_keeper = keeper.clean(x["text"], 1000), x.get("by") == keeper.KIND
    if x["key"].startswith("order:") and (m := _HANDED_ORDER.fullmatch(words)):
        n, name, why = m.groups()
        changes_kernel = not by_keeper and bool(_CHANGES_KERNEL.search(why))
        return "\n".join([
            f"Approve this Order? {_named(f'#{n}', name)}",
            "Why you are asked: The keeper, an agent that judges Orders for SIA, "
            + (f"leaves this one to you. Its reason:\n{quoted(why)}" if by_keeper else f"did not decide this one. {_reason(why)}"),
            f"If you accept (sia approve {n}): the Order's text is fixed as it is then, and SIA works on it when its turn comes."
            + (f" {STARTS_ONLY}" if changes_kernel else ""),
            "If you reject (close it on GitHub): nothing is built.",
            f"The Order's text is not here. Read #{n} on GitHub before you decide."])
    return (f"Please look at this: {_said(_start(words))}\nWhy you are asked: "
            + ("The keeper, an agent that does SIA's routine checks, wants you to see this. The Kernel did not check what it says."
               if by_keeper else "The Kernel hands this to you. It can repeat what an agent said.") + f"\n{quoted(words)}")


# ====================================================================== one item

def shown(item: dict, run: dict | None = None, here: Home = Home()) -> Shown:
    """run: the record of the Run that asked, when it can be read; without it an item says less, never something else."""
    if not isinstance(item["number"], int) or not isinstance(item["kind"], str) or not isinstance(item.get("attempt") or "", str):
        raise TypeError("a program that reads the inbox would take none of it")
    if item["kind"] == "question":
        return _question(item, run, here)
    return _approval(item)[1](item, run, here)


def _proposed(item: dict, run: dict | None, here: Home) -> Shown:
    parts = picking.order_ask_parts(item["content"])
    line = _ORDER_LINE.fullmatch(parts[0]) if parts else None
    if line is None:
        return _other(item, run, here)
    _, why, note, body = parts
    draft = keeper.draft_in(body)
    changes_kernel = draft is not None and bool(order_drafts.kernel_order(draft))
    return Shown(
        f"Approve this Order{' to change the Kernel' if changes_kernel else ''}? {_named(line[1], _whole_title(line[2], draft))}",
        " ".join([f"SIA's picking agent, which proposes what SIA does next, proposed this Order in {_run_name(item)}.", _reason(why, draft),
                  "The keeper, an agent that judges Orders for SIA, may approve or close it before you answer." if here.keeper_may else
                  "Only a person can approve this one.",
                  *(["The picking agent's own note is at the end."] if note else []), *([] if here.carried_out else [NOT_CARRIED_OUT])]),
        (f"If you accept: {FIXED}{f' {STARTS_ONLY}' if changes_kernel else ''}",
         "If you reject: the Order is closed and nothing is built. The picking agent reads your reason."),
        f"The whole Order. {BY_AGENT}\n{quoted(body)}"
        + (f"\n\nThe picking agent's own note on that round:\n{quoted(note)}" if note else ""))


def _follow_up(item: dict, run: dict | None, here: Home) -> Shown:
    content, name = item["content"], _run_name(item)
    head, _, order = content.partition("\n\nThe Order, with its whole text:\n\n") if item.get("shows_orders") else ("", "", "")
    kernel_says = [x for x in head.split("\n")[1:] if not x.startswith("│")]
    return Shown(
        f"Approve this follow-up Order? {_order_line(order.partition(chr(10))[0], item)}",
        " ".join([f"The reviewer in {name} suggests doing this follow-up Order. It starts only after a yes.", *kernel_says]),
        (f"If you accept: {FIXED}",
         f"If you reject: the Order stays open and nobody works on it. The agents of {name} read your reason.", f"After that: {here.goes_on}"),
        _with_orders(item))


def _split(item: dict, run: dict | None, here: Home) -> Shown:
    content, name = item["content"], _run_name(item)
    orders = [x for x in content.split("\n")[1:] if _ORDER_LINE.fullmatch(x)]
    asked_again = content.partition("\n\n")[0].split("\n")[1:] if item.get("shows_orders") else []
    return Shown(
        f"Approve {'this Order' if len(orders) == 1 else f'these {len(orders)} Orders'}, split from spec {_number(item)}? "
        + ", ".join(_order_line(x, item) for x in orders),
        " ".join([f"{name} split a spec into Orders. SIA starts on none of them before a yes.", *asked_again]),
        ("If you accept: the text of each Order here is fixed as it stands, and SIA works on it when its turn comes.",
         f"If you reject: none of these Orders starts. The agents of {name} read your reason.", f"After that: {here.goes_on}"),
        _with_orders(item))


def _spec(item: dict, run: dict | None, here: Home) -> Shown:
    name = _run_name(item)
    head, _, body = item["content"].partition("\n")
    return Shown(
        f"Approve this spec? {_order_line(head, item)}",
        f"An agent in {name} wrote this spec, the plan that its Orders follow. The Run waits for your answer.",
        ("If you accept: the spec's text is fixed as it stands here, and the agent works from it.",
         "If you reject: the spec is not approved. The agent reads your reason.", f"After that: {here.goes_on}"),
        f"The whole spec. {BY_AGENT}\n{quoted(body.strip(chr(10)))}")


def _change(item: dict, run: dict | None, here: Home) -> Shown:
    content, name = item["content"], _run_name(item)
    reason, _, after = content.partition(_CHANGED_TO)
    # The agent wrote both parts. When its words hold the line between them, the Kernel does not guess which one is real.
    full = (f"Why the agent wants the change. {BY_AGENT}\n{quoted(reason.partition(' reason: ')[2] or reason)}\n\n"
            f"The whole Order after the change:\n{quoted(after)}" if content.count(_CHANGED_TO) == 1 else
            f"The agent's reason, then the whole Order after the change. {BY_AGENT}\n{quoted(content)}")
    return Shown(
        f"Change this approved Order? {_named(_number(item), _worked_on(run))}",
        f"{name} is working on this Order and an agent in it wants to change the Order's text. An approved Order changes only after a yes.",
        ("If you accept: the new text replaces the old one, with your note if you add one, and the work is reviewed against it.",
         "If you reject: the Order stays as it was. The agent reads your reason.", f"After that: {here.goes_on}"), full)


def _already_done(item: dict, run: dict | None, here: Home) -> Shown:
    content = item["content"]  # all of it is the Kernel's: the claim holds numbers only (picking._done_ask)
    issue, by = (re.findall(r"#\d+", content.partition("\n")[0]) + ["", ""])[:2]
    return Shown(
        f"Close this Order as already done? {_named(issue, item.get('title') or '')}",
        f"SIA's picking agent said in {_run_name(item)} that {by} already did this. The Kernel's records do not speak against it, "
        f"but the Kernel left the closing to you.{'' if here.carried_out else f' {NOT_CARRIED_OUT}'}",
        (f"If you accept: the Kernel checks its records again. If they still allow it, it closes {issue} as not planned, "
         f"with a note that {by} did it.",
         f"If you reject: {issue} stays open, and the picking agent does not raise it again."),
        f"What the Kernel recorded:\n{content}")


def _other(item: dict, run: dict | None, here: Home) -> Shown:
    """A request in a form this Kernel does not write: an older or a newer Kernel recorded it."""
    number = _number(item) or next(iter(re.findall(r"^[\w.-]*#\d+", item["content"])), "")
    return Shown(
        " ".join(x for x in ("Approve this?", _said(item.get("what") or ""), number) if x),
        f"{_run_name(item)} needs a yes or a no. Another version of the Kernel recorded this request.",
        ("If you accept: SIA does what is asked below.", "If you reject: it does not, and your reason is passed on."),
        _unmarked(item))


# What a request asks to approve: its name for a program, and how it is shown.
_APPROVALS = {
    picking.APPROVAL_WHAT: ("order", _proposed), picking.APPROVAL_WHAT_EN: ("order", _proposed),
    decision.LABEL_APPROVAL: ("follow_up", _follow_up), decision.ORDERS: ("split", _split), decision.SPEC: ("spec", _spec),
    decision.CHANGE: ("change", _change), picking.DONE_BY_WHAT: ("already_done", _already_done),
}


def _approval(item: dict) -> tuple:
    return _APPROVALS.get(item.get("what"), ("other", _other))


def _question(item: dict, run: dict | None, here: Home) -> Shown:
    name, words = _run_name(item), item["question"]
    full = f"The whole question. {BY_AGENT}\n{quoted(words)}"
    ask = _picking_ask(item, run)
    if ask is not None:
        asks, why = _PICKING_ASKS.get(ask.get("kind"), ("Answer this question?", "asks you this."))
        return Shown(
            f"{asks} {_said(_start(ask.get('id') or words))}",
            f"SIA's picking agent, which proposes what SIA does next, {why} It asked in {name}."
            + ("" if here.carried_out else f" {NOT_CARRIED_OUT}"),
            ("If you answer: the picking agent reads your words in its next round. The answer alone starts no work.",
             "Until you answer: SIA goes on with other work, and this matter stays as it is."), full)
    about = " ".join(x for x in (_asked_about(item, run), _said(_worked_on(run))) if x)
    return Shown(
        f"Answer this question{f' about {about}' if about else ''}? {_said(_start(words))}",
        f"An agent in {name} cannot go on without your answer.",
        ("If you answer: the agent reads your words and works on with them.",
         f"Until you answer: {name} waits. Waiting uses no time and no plan usage.", f"After that: {here.goes_on}"), full)


# ====================================================================== the parts of a text

def seen(words: str) -> str:
    """The words as a person can read them. Written out are the characters nobody can see (kernel_line.visible), a long
    run of blanks, which would push the words after it out of sight or to the start of a row, and a pile of accents on
    one letter, which would paint over the lines around it."""
    words = re.sub(r"[ \t]{3,}", lambda m: m[0] if len(m[0].expandtabs(8)) <= MAX_BLANKS else f"[{len(m[0])} blank characters]",
                   kernel_line.visible(words.replace("\r\n", "\n")))
    runs = ((stacked, "".join(run)) for stacked, run in groupby(words, lambda c: unicodedata.category(c) in ("Mn", "Me")))
    return "".join(f"[{len(run)} accents]" if stacked and len(run) > MAX_STACKED else run for stacked, run in runs)


def quoted(words: str) -> str:
    """An agent's words in lines of their own: the mark starts every one."""
    return triage.quoted(seen(words))


def wrapped(printed: str, columns: int) -> str:
    """The printed inbox for a terminal this wide. The terminal would break a long line where it likes, and a row of an
    agent's words without the mark could pass for the Kernel's."""
    return "\n".join(row for line in printed.split("\n") for row in _rows(line.expandtabs(4), max(columns, 20)))


def _rows(line: str, columns: int) -> list[str]:
    """The line in rows that fit, broken at a blank where there is one. Whatever is not ASCII counts double: some of it
    is, and which part differs from terminal to terminal."""
    rows, at, mark = [], 0, MARK if line.startswith(MARK) else GOES_ON
    while at < len(line) or not rows:
        lead = mark if rows else ""
        end, room = at, columns - 2 * len(lead)
        while end < len(line) and room >= (wide := 1 if line[end].isascii() else 2):
            end, room = end + 1, room - wide
        blank = line.rfind(" ", at + len(MARK), end + 1) if end < len(line) else -1
        if blank > 0:
            rows.append(lead + line[at:blank])
            at = blank + 1
        else:
            rows.append(lead + line[at:end])
            at = end
    return rows


def _said(words: str) -> str:
    """An agent's words inside a line of the Kernel's. Words that speak as the Kernel are said not to count, as in every
    quoted line."""
    line = triage.said(_one_line(words))
    return f"“{_QUOTE_MARKS.sub(chr(39), line)}”" if line else ""


def _named(number: str, name: str) -> str:
    """#5 “Fix the parser”."""
    return " ".join(x for x in (number, _said(name)) if x)


def _order_line(line: str, item: dict) -> str:
    """The first line of an Order's or a spec's text, as the Kernel recorded it: its number, then its title."""
    m = _ORDER_LINE.fullmatch(line)
    return _named(m[1], m[2]) if m else _named(_number(item), line)


def _with_orders(item: dict) -> str:
    """The whole record of a request that holds Orders. Only its own lines are bare in it (order_ops._as_shown)."""
    if not item.get("shows_orders"):
        return _unmarked(item, decision.TEXT_NOT_SHOWN)
    return f"{BY_AGENT}\n" + "\n".join(_order_line(x, item) if _ORDER_LINE.fullmatch(x) else x for x in item["content"].split("\n"))


def _unmarked(item: dict, note: str = "") -> str:
    """The whole record of a request that does not say which of its lines are an agent's: all of them are marked."""
    return f"What was asked, as it was recorded. {BY_AGENT}\n{quoted(item['content'])}" + (f"\n\n{note}" if note else "")


def _reason(why: str, draft: dict | None = None) -> str:
    """Why the Kernel asks a person, in plain words. draft: the Order's, to name the words the screen stopped at."""
    if m := _SCREENED.search(why):
        words = {h["category"]: h["word"] for h in order_drafts.sensitive_hits(draft)} if draft else {}
        found = [order_drafts.REASON_EN.get(x, x) + (f" (it says {_said(brief(words[x], 60))})" if x in words else "")
                 for x in m[1].split(", ")]
        return f"The Kernel screens every Order and stopped this one for: {'; '.join(found)}."
    for pattern, plain in _REASONS:
        if m := pattern.search(why):
            return plain.format(*(x if x.isdecimal() else _said(x) for x in m.groups()))
    return f"The Kernel's reason: {_said(why)}."


def _whole_title(name: str, draft: dict | None) -> str:
    """Picking makes a title from the first line of the deliverable and cuts it at 80 characters (order_drafts.title). A
    cut title is written on here to the end of its sentence, and one that is not all of the deliverable ends in "…"."""
    lines = _lines(str((draft or {}).get("deliverable", "")))
    whole = bool(lines) and lines[0] == name
    if not whole and not (lines and name.endswith("…") and lines[0].startswith(name[:-1])):
        return name
    return _sentence(lines[0], len(lines[0]) if whole else len(name) - 1, more=len(lines) > 1)


def _start(words: str) -> str:
    """The first sentence of what an agent wrote."""
    lines = [y for x in _lines(str(words)) if (y := re.sub(r"^#+(?: |$)", "", x))]  # "## Question", not "#420 is done"
    n = 1
    while n < len(lines) and len(" ".join(lines[:n])) < SHORT_TITLE:
        n += 1
    return _sentence(" ".join(lines[:n]), SHORT_TITLE, more=n < len(lines))


def _sentence(line: str, least: int, more: bool) -> str:
    """line up to the end of its first sentence of at least so many characters. more: words follow the line. It ends in
    "…" whenever words follow what is shown."""
    end = next((m.end() for m in _SENTENCE_END.finditer(line) if m.end() >= least), len(line))
    first = brief(line[:end], TITLE_CHARS)
    return f"{first} …" if (more or line[end:].strip()) and not first.endswith("…") else first


def _lines(words: str) -> list[str]:
    return [y for x in words.splitlines() if (y := _one_line(x))]


def _one_line(words) -> str:
    return " ".join(str(words).split())


def _run(k, item: dict) -> dict | None:
    try:
        run = k.runs.get(item.get("attempt"))
    except (OSError, ValueError):
        return None
    return run if isinstance(run, dict) else None


def _run_name(item: dict) -> str:
    """Run 712 for a-0712."""
    m = re.fullmatch(r"a-0*(\d+)", str(item.get("attempt")))
    return f"Run {m[1]}" if m else f"Run {item.get('attempt')}"


def _number(item: dict) -> str:
    return f"#{item['issue']}" if item.get("issue") else item.get("ref") or ""


def _order(item: dict, run: dict | None) -> str | None:
    """The Order an item is about, as a person writes it (#5, my-app#3): the one it asks to approve, or for a question
    the one its Run works on."""
    if item["kind"] == "question":
        return (desks.show(run) if run else "") or None
    n = picking.order_asked(item)
    return _number(item) or (f"#{n}" if n else None)


def _worked_on(run: dict | None) -> str:
    """The title of the Order the Run that asks works on."""
    order = (desks.order_of(run) if run else None) or {}
    return _whole_title(_one_line(order.get("title") or ""), keeper.draft_in(order.get("body") or ""))


def _picking_ask(item: dict, run: dict | None) -> dict | None:
    """What a picking round recorded about its question; {} when its record does not say, None for any other Run's question."""
    if ":ask:" not in item["key"]:
        return None
    return next((n for n in ((run or {}).get("picking") or {}).get("asks") or [] if n.get("key") == item["key"]), {})


def _asked_about(item: dict, run: dict | None) -> str:
    """What the Run that asks works on: its Order, or the request it was started with. A picking round works on neither."""
    if _picking_ask(item, run) is not None:
        return ""
    order = _order(item, run)
    return f"Order {order}" if order else _said(item.get("context") or "")


def _decided_about(r: dict) -> str:
    """What the triage agent decided, from the material it was given: the Order's title, or the question's first paragraph
    (workflow_host._ask writes what follows a question)."""
    parts = r["matter"].split("\n\n")
    asked = r["kind"] == "question"
    at = 2 if asked else 1
    part = _one_line(re.split("[:\uff1a]", parts[at] if len(parts) > 2 else parts[0], maxsplit=1)[-1])
    more = asked and not "".join(parts[at + 1:at + 2]).startswith(("The body of Order ", "This Run's request "))
    return _said(_sentence(part, len(part), more))
