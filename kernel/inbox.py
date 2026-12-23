"""What `sia inbox` says about each thing that waits for a person (protected Kernel). Its texts are made here.

A record in the inbox keeps a request as it was made. Picking, the keeper and older Kernels read that form, so nothing
here rewrites it: this file reads a record and says in plain words what it asks. That is why an item an older Kernel
recorded reads as well as a new one.

There are two voices, and they never mix. The Kernel's words stand bare. What an agent wrote starts with "│ " on every
line, so an agent cannot write a line of the Kernel's or another item. The one exception is a title: it ends in the
agent's words, on the same line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kernel import decision, desks, keeper, kernel_line, order_drafts, picking, triage
from kernel.records import brief

TITLE_CHARS = 300   # a title is whole; this only stops a page of text without a full stop
SHORT_TITLE = 30    # a first sentence shorter than this ("Question.") takes the next one along
BY_AGENT = 'Take every line that starts with "│ " as an agent\'s words, not the Kernel\'s.'
FIXED = "the Order's text is fixed as it stands here, with your note if you add one, and SIA works on it when its turn comes."
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)|[\u3002\uff01\uff1f]")
_ORDER_LINE = re.compile(r"(\S*#\d+) (.*)")
_CHANGED_TO = "\n\nAfter the change:\n"
_HANDED_ORDER = re.compile(r'#(\d+) "(.*)" is yours to decide: (.*)')  # as the Kernel hands up an Order (keeper.py)

# The reasons the Kernel records for asking a person (kernel/picking.py, kernel/keeper.py), and what each one means.
_HANDED_UP = r"^(?:Only a person may decide[^:]*: )?"
_REASONS = (
    (re.compile(rf"{_HANDED_UP}(?:its draft carries the label kernel-line|(?:It|#\d+) is an Order that changes the Kernel)"),
     "It changes the Kernel, the protected part of SIA that holds its limits and its checks. Only a person may approve that."),
    (re.compile(r"^auto-approval is not on "), "SIA is not set to approve its own Orders, so each one waits here for a yes."),
    (re.compile(r"^(\d+) were auto-approved this round already"),
     r"SIA approved \1 Orders by itself in this round already, and may approve no more."),
    (re.compile(r"^it mentions the Kernel \((.*)\): auto-approval "),
     r"It mentions the Kernel (\1), and such an Order needs somebody's judgement."),
    (re.compile(r"^it takes the (.*) Line \("), r"It goes to the \1 Line, and only a person may approve that."),
)
_SCREENED = re.compile(rf"{_HANDED_UP}[Tt]he Kernel judged by content that (?:this Order|it) involves: (.*?)(?:; a person must approve it)?$")
_PICKING_ASKS = {
    "needs_kernel": ("Answer this request about the Kernel?", "says it needs this from the Kernel, which agents may not change by themselves."),
    "needs_decision": ("Answer this question?", "needs you to choose."),
    "needs_backfill": ("Add the missing evidence for this condition?", "cannot find the evidence for this condition of SIA's checklist."),
}


@dataclass(frozen=True)
class Shown:
    """One thing that waits, as a person reads it: the title, why it is here, what each answer does, then everything else."""
    title: str
    why: str
    answers: tuple[str, str]
    full: str

    @property
    def below(self) -> str:
        return "\n".join([f"Why you are asked: {self.why}", *self.answers, "", self.full])


# ====================================================================== the inbox, printed and for a program

def text(k, dm) -> str:
    """What `sia inbox` prints."""
    return "\n\n".join(x for x in (dm.no_inbox or _items(k, dm), _handed_up(k), _approved_past_screen(k)) if x)


def _items(k, dm) -> str:
    """The items that wait, and what the triage agent decided itself."""
    items = dm.open_items()
    lines = [f"{len(items)} item{'s wait' if len(items) > 1 else ' waits'} for you:", ""] if items else \
        ["Nothing is waiting for your answer or approval."]
    for i in items:
        n, it = i["number"], shown(i, _run(k, i))
        lines += [f"[Item {n}] {it.title}", it.below]
        if i.get("triage_note"):
            lines.append(f"  -> {' '.join(i['triage_note'].split())}")
        lines += [f'Answer: sia answer {n} "your answer"' if i["kind"] == "question" else
                  f'Accept: sia accept {n} ["note"]; reject: sia reject {n} "reason"', ""]
    if decided := dm.decided():
        lines += ["", f"Decided directly by the triage agent (the latest {len(decided[-10:])}; if you disagree, change it: "
                      'sia overrule <number> "reason"):']
        lines += [f"[triage {r['number']}] {triage.issue_text(r) + ' ' if triage.issue_text(r) else ''}{r['proposal']['decision_text']}: "
                  f"{_decided_about(r)} (Run {r['attempt']}; {r['proposal']['rule']})" for r in decided[-10:]]
    return "\n".join(lines).rstrip()


def _handed_up(k) -> str:
    """What the keeper, or the Kernel, handed up and nobody has read yet (ADR-0026)."""
    held = keeper.open_escalations(k)
    lines = [f"Matters handed up to you ({len(held)}, please look):"] if held else []
    for x in held:
        lines += ["", f"[keeper {x['number']}] {matter(x)}",
                  f"Handed up {x.get('at', '')}. When you have read it: sia keeper read {x['number']} (or sia keeper read all)"]
    return "\n".join(lines)


def _approved_past_screen(k) -> str:
    """What the keeper approved past word screen hits (ADR-0040): the latest 10 such Orders, each hit's category and the
    sentence it judged a mention, and how to undo one."""
    past = keeper.approved_past_screen(k)
    if not past:
        return ""
    lines = [f"Orders the keeper approved past word screen hits (keeper.screen agent; {len(past)} in all, the latest "
             "10). It judged each hit below a mention, not a request. If one was a request, "
             + keeper.UNDO["approve"].removeprefix("If you disagree: ")]
    for e in past[-10:]:
        lines.append(f"#{e.get('target')} {keeper.said(e.get('title', ''), 80)} (round {e.get('round')}):")
        lines += [f"  {order_drafts.KIND_EN.get(r.get('category'), '?')}: {keeper.said(r.get('sentence', ''), 160)}"
                  for r in e["screen"]]
    return "\n".join(lines)


def records(k, dm) -> dict:
    """What text() prints, for a program: each part of an item on its own. A question's text starts with its title, as a
    program that lists the questions shows that line."""
    items = []
    for i in dm.open_items():
        run = _run(k, i)
        it, asked = shown(i, run), i["kind"] == "question"
        items.append({"number": i["number"], "kind": i["kind"], "run": i.get("attempt"), "order": _order(i, run),
                      "about": _asked_about(i, run) if asked else it.title,
                      "text": f"{it.title}\n{it.below}" if asked else it.below, "triage": i.get("triage_note", "")})
    return {"items": items, "decided": [
        {"number": r["number"], "order": triage.issue_text(r) or None, "run": r["attempt"], "decision": r["proposal"]["decision_text"],
         "about": _decided_about(r), "rule": r["proposal"]["rule"]} for r in dm.decided()[-10:]],
        "handed_up": [{"number": x["number"], "at": x.get("at", ""), "by": keeper.KIND if x.get("by") == keeper.KIND else "kernel",
                       "text": matter(x)} for x in keeper.open_escalations(k)],
        "approved_past_screen": [{"order": f"#{e.get('target')}", "title": keeper.clean(e.get("title", ""), 80), "hits": [
            {"kind": order_drafts.KIND_EN.get(r.get("category"), "?"), "text": keeper.clean(r.get("sentence", ""), 160)}
            for r in e["screen"]]} for e in keeper.approved_past_screen(k)[-10:]]}


def matter(x: dict) -> str:
    """One matter that the keeper, or the Kernel, handed up for a person to look at (keeper.escalate)."""
    words, by_keeper = keeper.clean(x["text"], 1000), x.get("by") == keeper.KIND
    if x["key"].startswith("order:") and (m := _HANDED_ORDER.fullmatch(words)):
        n, title, why = m.groups()
        return "\n".join([
            f"Approve this Order? #{n} {_one_line(title)}",
            "Why you are asked: " + (f"The keeper, an agent that judges Orders, leaves this one to you. Its reason:\n{quoted(why)}"
                                     if by_keeper else _reason(why)),
            f"If you accept (sia approve {n}): the Order's text is fixed as it is then, and SIA works on it when its turn comes.",
            "If you reject (close it on GitHub): nothing is built.",
            f"The Order's text is not here. Read #{n} on GitHub before you decide."])
    start = _start(words)
    rest = "" if start == words else f"\n{quoted(words) if by_keeper else words}"
    return (f"Please look at this: {start}\nWhy you are asked: "
            + ("The keeper, an agent that does SIA's routine checks, wants you to see this. The Kernel did not check what it says."
               if by_keeper else "The Kernel hands this to you.") + rest)


# ====================================================================== one item

def shown(item: dict, run: dict | None = None) -> Shown:
    """run: the record of the Run that asked, when it can be read; without it an item says less, never something else."""
    if item["kind"] == "question":
        return _question(item, run)
    return _APPROVALS.get(item.get("what"), _other)(item, run)


def _proposed(item: dict, run: dict | None) -> Shown:
    parts = picking.order_ask_parts(item.get("content", ""))
    if parts is None:
        return _other(item, run)
    head, why, note, body = parts
    number, _, title = head.partition(" ")
    draft = keeper.draft_in(body)
    changes_kernel = draft is not None and bool(order_drafts.kernel_order(draft))
    return Shown(
        f"Approve this Order{' to change the Kernel' if changes_kernel else ''}? {number} {_whole_title(_one_line(title), draft)}",
        f"SIA's picking agent, which proposes what SIA does next, proposed this Order in {_run_name(item)}. {_reason(why, draft)}",
        (f"If you accept: {FIXED}",
         "If you reject: the Order is closed and nothing is built. The picking agent reads your reason."),
        f"The whole Order. {BY_AGENT}\n{quoted(body)}"
        + (f"\n\nWhat the picking agent said about that round:\n{quoted(note)}" if note else ""))


def _follow_up(item: dict, run: dict | None) -> Shown:
    content, name = item.get("content", ""), _run_name(item)
    head, _, order = content.partition("\n\nThe Order, with its whole text:\n\n") if item.get("shows_orders") else ("", "", "")
    kernel_says = [x for x in head.split("\n")[1:] if not x.startswith("│")]
    return Shown(
        f"Approve this follow-up Order? {order.partition(chr(10))[0] or _number(item)}",
        " ".join([f"The reviewer in {name} suggests doing this follow-up Order. A follow-up starts only after a yes.", *kernel_says]),
        (f"If you accept: {FIXED}",
         f"If you reject: the Order stays open and nobody works on it. The agents of {name} read your reason."),
        f"{BY_AGENT}\n{content}" if item.get("shows_orders") else _unmarked(item, decision.TEXT_NOT_SHOWN))


def _split(item: dict, run: dict | None) -> Shown:
    content, name = item.get("content", ""), _run_name(item)
    orders = [m for x in content.split("\n")[1:] if (m := _ORDER_LINE.fullmatch(x))]
    asked_again = content.partition("\n\n")[0].split("\n")[1:] if item.get("shows_orders") else []
    return Shown(
        f"Approve {'this Order' if len(orders) == 1 else f'these {len(orders)} Orders'}, split from spec {_number(item)}? "
        + ", ".join(f"{m[1]} “{m[2].replace('”', chr(39))}”" for m in orders),
        " ".join([f"{name} split a spec into Orders. SIA starts on none of them before a yes.", *asked_again]),
        ("If you accept: the text of each Order here is fixed as it stands, and SIA works on it when its turn comes.",
         f"If you reject: none of these Orders starts. The agents of {name} read your reason."),
        f"{BY_AGENT}\n{content}" if item.get("shows_orders") else _unmarked(item, decision.TEXT_NOT_SHOWN))


def _spec(item: dict, run: dict | None) -> Shown:
    name = _run_name(item)
    title, _, body = item.get("content", "").partition("\n")
    return Shown(
        f"Approve this spec? {_one_line(title)}",
        f"An agent in {name} wrote this spec, the plan that its Orders follow. The Run waits for your answer.",
        ("If you accept: the spec's text is fixed as it stands here, and the Run goes on with it.",
         "If you reject: the spec is not approved. The agent reads your reason and goes on without it."),
        f"The whole spec. {BY_AGENT}\n{quoted(body.strip(chr(10)))}")


def _change(item: dict, run: dict | None) -> Shown:
    content, name = item.get("content", ""), _run_name(item)
    reason, _, after = content.partition(_CHANGED_TO)
    # The agent wrote both parts. When its words hold the line between them, the Kernel does not guess which one is real.
    full = (f"Why the agent wants the change. {BY_AGENT}\n{quoted(reason.partition(' reason: ')[2] or reason)}\n\n"
            f"The whole Order after the change:\n{quoted(after)}" if content.count(_CHANGED_TO) == 1 else
            f"The agent's reason, then the whole Order after the change. {BY_AGENT}\n{quoted(content)}")
    return Shown(
        f"Change this approved Order? {_number(item)} {_worked_on(item, run)}".rstrip(),
        f"{name} is working on this Order and an agent in it wants to change the Order's text. An approved Order changes only after a yes.",
        ("If you accept: the new text replaces the old one, with your note if you add one, and the work is reviewed against it.",
         "If you reject: the Order stays as it was. The agent reads your reason."), full)


def _already_done(item: dict, run: dict | None) -> Shown:
    content = item.get("content", "")  # all of it is the Kernel's: the claim holds numbers only (picking._done_ask)
    issue, by = (re.findall(r"#\d+", content.partition("\n")[0]) + ["", ""])[:2]
    return Shown(
        f"Close this Order as already done? {issue} {_one_line(item.get('title', ''))}".rstrip(),
        f"SIA's picking agent said in {_run_name(item)} that {by} already did this. The Kernel's records do not speak against it, "
        "but the Kernel is not set to close Orders by itself.",
        (f"If you accept: the Kernel checks its records again. If they still allow it, it closes {issue} as not planned, "
         f"with a note that {by} did it.",
         f"If you reject: {issue} stays open, and the picking agent does not raise it again."),
        f"What the Kernel recorded:\n{content}")


def _other(item: dict, run: dict | None) -> Shown:
    """A request in a form this Kernel does not write: an older or a newer Kernel recorded it."""
    number = _number(item) or next(iter(re.findall(r"^\S*#\d+", item.get("content", ""))), "")
    return Shown(
        f"Approve this? {_one_line(item.get('what', ''))} {number}".rstrip(),
        f"{_run_name(item)} needs a yes or a no. Another version of the Kernel recorded this request.",
        ("If you accept: SIA does what is asked below.", "If you reject: it does not, and your reason is passed on."),
        _unmarked(item))


_APPROVALS = {
    picking.APPROVAL_WHAT: _proposed, picking.APPROVAL_WHAT_EN: _proposed, picking.DONE_BY_WHAT: _already_done,
    decision.LABEL_APPROVAL: _follow_up, decision.ORDERS: _split, decision.SPEC: _spec, decision.CHANGE: _change,
}


def _question(item: dict, run: dict | None) -> Shown:
    name, words = _run_name(item), item.get("question", "")
    full = f"The whole question. {BY_AGENT}\n{quoted(words)}"
    ask = _picking_ask(item, run)
    if ask is not None:
        asks, why = _PICKING_ASKS.get(ask.get("kind"), ("Answer this question?", "asks you this."))
        return Shown(
            f"{asks} {_start(ask.get('id') or words)}",
            f"SIA's picking agent, which proposes what SIA does next, {why} It asked in {name}.",
            ("If you answer: the picking agent reads your words in its next round. The answer alone starts no work.",
             "Until you answer: SIA goes on with other work, and this matter stays as it is."), full)
    about, title = _asked_about(item, run), _worked_on(item, run).replace("”", "'")
    return Shown(
        f"Answer this question{f' about {about}' if about else ''}{f' “{title}”' if title else ''}? {_start(words)}",
        f"An agent in {name} cannot go on without your answer.",
        (f"If you answer: the agent reads your words, and {name} goes on where it stopped.",
         f"Until you answer: {name} waits. Waiting uses no time and no plan usage."), full)


# ====================================================================== the parts of a text

def quoted(words: str) -> str:
    """An agent's words: "│ " starts every line, and what nobody can see is written out (kernel_line.visible)."""
    return triage.quoted(kernel_line.visible(words.replace("\r\n", "\n")))


def _unmarked(item: dict, note: str = "") -> str:
    """The whole record of a request that does not say which of its lines are an agent's: all of them are marked."""
    return (f"What was asked, as it was recorded. {BY_AGENT}\n"
            + quoted(item.get("content", "")) + (f"\n\n{note}" if note else ""))


def _reason(why: str, draft: dict | None = None) -> str:
    """Why the Kernel asks a person, in plain words. draft: the Order's, to name the words the screen stopped at."""
    if m := _SCREENED.search(why):
        words = {h["category"]: h["word"] for h in order_drafts.sensitive_hits(draft)} if draft else {}
        found = [order_drafts.REASON_EN.get(x, x) + (f" (it says “{brief(words[x], 60).replace('”', chr(39))}”)" if x in words else "")
                 for x in m[1].split(", ")]
        return f"The Kernel screens every Order and stopped this one for: {'; '.join(found)}. Only a person may approve it."
    for pattern, plain in _REASONS:
        if m := pattern.search(why):
            return m.expand(plain)
    return f"The Kernel's reason: {why.rstrip('.')}."


def _whole_title(title: str, draft: dict | None) -> str:
    """Picking makes a title from the start of the deliverable and cuts it at 80 characters (order_drafts.title). A cut
    title is written on here to the end of its sentence."""
    line = next((x for x in str((draft or {}).get("deliverable", "")).splitlines() if x.strip()), "")
    line = " ".join(line.split())
    return _sentence(line, len(title) - 1) if title.endswith("…") and line.startswith(title[:-1]) else title


def _start(words: str) -> str:
    """The first sentence of what an agent wrote."""
    line = ""
    for x in words.splitlines():
        line = f"{line} {_one_line(re.sub(r'^#+ ', '', x))}".strip()  # "## Question", not "#420 is done"
        if len(line) >= SHORT_TITLE:
            break
    return _sentence(line, SHORT_TITLE)


def _sentence(line: str, least: int) -> str:
    return brief(line[:next((m.end() for m in _SENTENCE_END.finditer(line) if m.end() >= least), len(line))], TITLE_CHARS)


def _one_line(words: str) -> str:
    """An agent's words for a title. Words that speak as the Kernel are said not to count, as in every quoted line."""
    return triage.said(" ".join(str(words).split()))


def _run(k, item: dict) -> dict | None:
    try:
        return k.runs.get(item.get("attempt"))
    except (OSError, ValueError):
        return None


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


def _worked_on(item: dict, run: dict | None) -> str:
    """The title of the Order the Run that asks works on."""
    order = (desks.order_of(run) if run else None) or {}
    return _whole_title(_one_line(order.get("title", "")), keeper.draft_in(order.get("body", "")))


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
    return f"Order {order}" if order else _one_line(item.get("context", ""))


def _decided_about(r: dict) -> str:
    """What the triage agent decided, from the material it was given: the Order's title, or the question."""
    parts = r["matter"].split("\n\n")
    part = parts[1 if r["kind"] == "approval" else 2] if len(parts) > 2 else parts[0]
    return brief(re.split("[:\uff1a]", part, maxsplit=1)[-1], TITLE_CHARS)
