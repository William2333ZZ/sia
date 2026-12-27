"""What `sia inbox` says about each thing that waits for a person (protected Kernel). Its texts are made here.

A record in the inbox keeps a request as it was made. Picking, the keeper and older Kernels read that form, so nothing
here rewrites it: this file reads a record and says in plain words what it asks. That is why an item an older Kernel
recorded reads as well as a new one. A record that cannot be read is shown as it is, among the others. Only the showing goes
on: while a record is damaged, nothing takes or uses an answer (decision.Damaged), and the inbox says so.

There are two voices, and they never mix. The Kernel's words stand bare. An agent's are marked in one of two ways:
- in lines of their own (theirs). A Line knows whose it is, and the mark "│ " goes in front of an agent's only when the
  text is printed: once, or in a terminal on every row the line takes. Before the mark, the Kernel says of a line in a
  change whether it goes out or comes in;
- inside a line of the Kernel's, such as a title, between “ and ” (_said), with no such mark left in the words themselves.
Words from a record are cleaned once (seen), before a Line is made of them. A Line takes no others, and nothing cleans,
cuts or takes apart a text after that: so no mark counts as an agent's word, and no agent's word as a mark.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import groupby

from kernel import decision, desks, keeper, kernel_gate, kernel_line, order_drafts, picking, step, triage
from kernel.order_changes import IN, OUT, STAYS, Changes, Piece, Row, compare
from kernel.records import brief

TITLE_CHARS = 300   # a title is whole; this only stops a page of text without a full stop
MAX_BLANKS = 16     # columns; more than any list or code in an Order needs
MAX_STACKED = 8     # accents on one letter; more than any written language needs
MARK, GOES_ON = "│ ", "↳ "  # what starts every row of an agent's line, and a row that goes on a line of the Kernel's
BEFORE_MARK = {"": "", STAYS: "    ", OUT: "out ", IN: " in "}  # and what stands before the mark, in a change
MIN_COLUMNS = 10    # no terminal is narrower
MIN_FOLDED = 4      # lines far from any change; fewer are printed as well
BY_AGENT = "The text with a border was written by AI, not by the Kernel."
ONLY_ONCE = f"{order_drafts.LEFT_OUT} `sia inbox --json` has it."
JUDGE = "The keeper, which judges Orders for SIA,"
FIXED = "the Order's text is fixed as it stands here, with your note if you add one, and SIA works on it when its turn comes."
# What a yes to an Order that changes the Kernel leads to, as the Kernel config has the Kernel Line now (kernel_gate.Settings).
STARTS_ONLY = "That yes only starts the work: the finished change needs another approval before SIA uses it (`sia kernel-pending` shows it)."
CHECKS_DECIDE = ("That yes only starts the work. SIA uses the finished change without asking you again when all its checks pass. If one "
                 "does not, or if the change touches the core of the Kernel, it is not used without another approval (`sia kernel-pending` "
                 "shows what waits).")
LINE_IS_OFF = ("As this home is set now, that work ends at once: SIA refuses the Order before any work is done on it, because the Kernel "
               "Line, the only way to change the Kernel, is off (kernel_line in the Kernel config).")
NOT_ON_THIS_COMPUTER = "On this computer that work ends at once: SIA refuses the Order before any work is done on it. {}."  # kernel_gate.not_here
_ORDER_LINE = re.compile(r"([\w.-]*#\d+) (.*)")
_CHANGED_TO = "\n\nAfter the change:\n"
NOT_FOUND = "The two texts were not compared, because the old one was not found. Read the whole new text."
UNCLEAR = "The two texts were not compared, because the Kernel cannot tell where the reason ends and the new text begins. Read both."
OLDER = ("An older version of SIA made this request. If somebody changed the Order after it was approved, this comparison does not "
         "show that, and a yes writes over it.")
EDITED = "Somebody changed this Order after it was approved. A yes writes over that text."
BLANKS_HERE = "Only the blanks differ in these two lines."
RENAMED = "Somebody changed the title of this Order after it was approved, to {}. A yes keeps that title."
# With which text the new one is compared (Shown.change).
COMPARED = {"approved": "What changes in the approved text, as the Kernel compared the two:", "now": "What changes in the text as it stands now:"}
_HANDED_ORDER = re.compile(r'#(\d+) "(.*)" is yours to decide: (.*)')  # as the keeper hands up an Order (keeper.settle_order)
_HIDDEN_BREAKS = re.compile("[\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")  # what ends a line here and there, and is no line end
# What looks like a quote mark, by the kind of character or by its name, so that one nobody thought of is caught too. Not
# letters, and not « and ‹, which look different. One alone that serves as an apostrophe in a word or a name stays.
_QUOTE_NAMES = re.compile(r"QUOTATION MARK|APOSTROPHE|PRIME|DITTO|GERESH|GERSHAYIM|(TURNED|REVERSED) COMMA|(?<!PROLONGED )VOICED SOUND|"
                          r"MODIFIER LETTER .*(ACCENT|LINE)|NIHSHVASA|SALTILLO")
_NO_QUOTE = re.compile("ANGLE QUOTATION|EMOJI MODIFIER")
_APOSTROPHES = frozenset("'`\u2018\u2019\u02bb\u02bc\u00b4\u2032\u05f3\ua78b\ua78c")

# The reasons the Kernel records for asking a person (kernel/picking.py, kernel/keeper.py), and what each one means.
# {0} is what the reason names. Who may approve is not said here: it can change after the record was made (_proposed).
_HANDED_UP = r"^(?:Only a person may decide[^:]*: )?"
_CHANGES_KERNEL = re.compile(rf"{_HANDED_UP}(?:its draft carries the label kernel-line|(?:It|#\d+) is an Order that changes the Kernel)")
CHANGES_KERNEL_PLAIN = "It changes the Kernel, the protected part of SIA that holds its limits and its checks."
_REASONS = (
    (_CHANGES_KERNEL, CHANGES_KERNEL_PLAIN),
    (re.compile(r"^auto-approval is not on "), "An Order that SIA proposes needs a yes before the work starts."),
    (re.compile(r"^(\d+) were auto-approved this round already"),
     "SIA approved {0} Orders by itself in that round already, the most it may."),
    (re.compile(r"^it mentions the Kernel \((.*)\): auto-approval "),
     "It mentions the Kernel ({0}), and such an Order needs somebody's judgement."),
    (re.compile(rf"{_HANDED_UP}it takes the ['\"]?(.*?)['\"]? Line \("), "It goes to the {0} Line, not to the default one."),
    (re.compile(rf"{_HANDED_UP}Too long: over the (\d+) characters"), "It is longer than the {0} characters that the keeper can see."),
)
_SCREENED = re.compile(rf"{_HANDED_UP}[Tt]he Kernel judged by content that (?:this Order|it) involves: (.*?)(?:; a person must approve it)?$")
_PICKING_ASKS = {
    "needs_kernel": ("Answer this request about the Kernel?", "found that it needs this from the Kernel, which it may not change by itself."),
    "needs_decision": ("Answer this question?", "needs you to choose."),
    "needs_backfill": ("Add the missing evidence for this condition?", "cannot find the evidence for this condition of its checklist."),
}


@dataclass(frozen=True)
class Home:
    """What is true of the items in this home and not in every one."""
    keeper_may: frozenset = frozenset()     # the numbers of those that the keeper may still answer
    keeper_left: Mapping[int, tuple[bool, str]] = field(default_factory=dict)  # why it answered others not (keeper.left_to_a_person)
    kernel_change: str = STARTS_ONLY        # what a yes to an Order that changes the Kernel leads to


@dataclass(frozen=True)
class Line:
    """One line of the inbox, ready to be shown. It knows whose it is: the mark is no part of its words. how: what a change
    does with an agent's line (order_changes)."""
    words: str
    by_agent: bool = False
    how: str = ""

    def __post_init__(self) -> None:
        if "\n" in self.words or seen(self.words) != self.words:
            raise ValueError("A line of the inbox takes only words that were cleaned (seen)")

    @property
    def mark(self) -> str:
        return f"{BEFORE_MARK[self.how]}{MARK}" if self.by_agent else ""

    def whole(self) -> str:
        """For a program, a pipe or a file: one line, however long."""
        return f"{self.mark}{self.words}"

    def rows(self, columns: int) -> list[str]:
        """For a terminal this wide, which would break a long line where it likes: a row of an agent's words without the
        mark could pass for the Kernel's. Broken at a blank where there is one. Whatever is not ASCII counts double: some
        of it is, and which part differs from terminal to terminal."""
        def wide(c: str) -> int:
            return 1 if c.isascii() else 2
        words, rows, at = self.words.expandtabs(4), [], 0
        while at < len(words) or not rows:
            lead = self.mark or (GOES_ON if rows else "")
            end, room = at, max(columns, MIN_COLUMNS) - sum(map(wide, lead))
            while end < len(words) and room >= wide(words[end]):
                end, room = end + 1, room - wide(words[end])
            blank = words.rfind(" ", at + 1, end + 1) if end < len(words) else -1
            rows.append(lead + words[at:end if blank < 0 else blank])
            at = end if blank < 0 else blank + 1
        return rows


@dataclass(frozen=True)
class Shown:
    """One thing that waits, as a person reads it: the title, why it is here, what each answer does, what a yes changes in an
    approved Order (by the text it is compared with, COMPARED), then everything else."""
    title: str
    why: str
    answers: tuple[str, ...]
    full: list[Line]
    change: dict[str, Changes] = field(default_factory=dict)
    once: list[Line] | None = None  # `full` without what stands in it twice

    def below(self, printed: bool = True) -> list[Line]:
        """printed: as a person reads it, with the change in it, and nothing twice. A program gets the change apart, and all of the rest."""
        return [Line(f"Why you are asked: {self.why}"), *map(Line, self.answers), Line(""), *(_listed(self.change) if printed else []),
                *(self.once if printed and self.once else self.full)]


# ====================================================================== the inbox, for a program and printed

def records(k, dm, advice: Sequence[dict] = ()) -> dict:
    """What waits, for a program: each part of an item on its own. The text of a question or of a matter starts with its
    title, as a program that lists them shows that line. In a field of one line, an agent's words are between “ and ”.
    advice: what SIA would answer, for each thing that has it (kernel/advice.py). Its "why" is an agent's words, its "title" is
    made as those here are.
    "change" is what a yes changes in an approved Order, one or two comparisons (_as_data); the text does not repeat it.
    "marked" says that each line of an agent's in the text starts with the mark: an agent can write "│ " too, and in the
    inbox of an older Kernel it means nothing. It is written here, never read from a record."""
    got = _gather(k, dm)

    def whole(x: dict, lines: list[Line]) -> dict:
        return {**{f: v for f, v in x.items() if f not in ("title", "below", "printed", "command")}, "text": "\n".join(line.whole() for line in lines), "marked": True}
    return {"items": [whole(i, i["below"] if i["kind"] == "approval" else [i["title"], *i["below"]]) for i in got["items"]],
            "decided": got["decided"], "handed_up": [whole(x, [x["title"], *x["below"]]) for x in got["handed_up"]],
            "approved_past_screen": got["approved_past_screen"], "advice": [{**x, "why": _words(x["why"])} for x in advice]}


def text(k, dm, columns: int = 0, beside: list[tuple[str, str]] = [], advice: Sequence[dict] = ()) -> str:
    """What `sia inbox` prints: the same, with the command that answers each item. columns: how wide the terminal is; 0 for
    a pipe or a file, where a line stays whole. beside: what waits for the person and is no item here, such as an Order without a
    yes: (the command that settles it, what it is). advice: as in records."""
    got = _gather(k, dm)
    would = {x["item"] or _yes_to(x["order"]): x for x in advice}
    parts = [*([_own(dm.no_inbox)] if dm.no_inbox else _items_printed(got["items"], got["decided"], got["held_up"], beside, would)),
             *_handed_up_printed(got["handed_up"], would), *_past_screen_printed(got["approved_past_screen"], got["past_screen_total"])]
    lines = [line for part in parts for line in (Line(""), *part)][1:]
    return "\n".join(row for line in lines for row in (line.rows(columns) if columns else [line.whole()]))


def in_short(k, dm) -> list[tuple[str, str]]:
    """What waits, each as (the command that settles it, its title), for `sia status`."""
    got = _gather(k, dm)
    items = [("sia inbox" if got["held_up"] or i["damaged"] else f'sia answer {i["number"]} "..."' if i["kind"] == "question" else
              f"sia accept {i['number']}", i["title"].words) for i in got["items"]]
    return items + [(x["command"], x["title"].words) for x in got["handed_up"]]


def _yes_to(order: str | int) -> str:
    """The command by which the person says yes to an Order that is no item here: 7, #7 or my-app#7."""
    return f"sia approve {str(order).removeprefix('#')}"


def _settles(x: dict) -> str:
    """The command that settles a matter which was handed up."""
    order = keeper.order_of(x)
    return _yes_to(order) if order else f"sia keeper read {_number_of(x)}"


def as_printed(k, dm) -> dict[int, tuple[str, str]]:
    """{an item's number: (its title, all that a person reads below it)}, for the keeper to advise on. A damaged one is left out."""
    return {i["number"]: (i["title"].words, "\n".join(line.whole() for line in i["printed"])) for i in _gather(k, dm)["items"] if not i["damaged"]}


def quoted(title: str) -> str:
    """An agent's words inside a line of the Kernel's that is made elsewhere, such as an Order's title on another screen."""
    return _said(brief(title, TITLE_CHARS))


def _gather(k, dm) -> dict:
    """All that the inbox shows. An item or a matter has a title, a Line, and what stands below it, Lines too."""
    given = keeper.order_verdicts(k)
    past, here, waiting = keeper.approved_past_screen(given), _home(k, dm, given), dm.waiting()
    return {"items": _each(waiting, lambda i: _item(k, i, here), lambda i: _lost_item(i, dm.damage(i))),
            "held_up": next((why for i in waiting if (why := dm.damage(i))), ""),
            "decided": _each(dm.decided()[-10:], _decided, _lost_decision),
            "handed_up": _each(keeper.open_escalations(k), lambda x: _handed_up(x, here), _lost_matter),
            "approved_past_screen": _each(past[-10:], _past_screen, _lost_approval), "past_screen_total": len(past)}


def _home(k, dm, verdicts: list[dict]) -> Home:
    line = kernel_gate.settings(k.config.raw())[0]
    try:
        may = keeper.may_answer(k, dm.open_items())
    except Exception:  # a damaged record stops a round of the keeper in the same place
        may = ()
    never = kernel_gate.not_here()
    return Home(keeper_may=frozenset(may), keeper_left=keeper.left_to_a_person(verdicts),
                kernel_change=NOT_ON_THIS_COMPUTER.format(never) if never else LINE_IS_OFF if not line.enabled else
                CHECKS_DECIDE if line.approver == "checks" else STARTS_ONLY)


def _each(of: list, make, lost) -> list[dict]:
    """make(record) for each. A damaged record, in whatever way, gives lost(record) and holds up none of the others."""
    out = []
    for record in of:
        try:
            out.append(make(record))
        except Exception:
            out.append(lost(record))
    return out


def _item(k, item: dict, here: Home) -> dict:
    run = _run(k, item)
    try:
        return _record(item, run, here)
    except Exception:  # the damage may be in the Run's record alone: without it an item says less, never something else
        return _record(item, None, here)


def _record(item: dict, run: dict | None, here: Home) -> dict:
    it, asked = shown(item, run, here), item["kind"] == "question"
    title, order = Line(it.title), _order(item, run)
    return {"number": item["number"], "kind": item["kind"], "approval": None if asked else _approval(item)[0],
            "run": _words(item["attempt"]) if item.get("attempt") else None, "order": _words(order) if order else None,
            "about": _asked_about(item, run) if asked else title.words, "triage": _words(item.get("triage_note") or ""),
            "change": _as_data(it.change), "damaged": False, "title": title, "below": it.below(False), "printed": it.below()}


def _decided(r: dict) -> dict:
    return {"number": _counted(r["number"]), "order": _words(triage.issue_text(r)) or None, "run": _words(r["attempt"]),
            "decision": _said(r["proposal"]["decision_text"]), "about": _decided_about(r), "rule": _said(r["proposal"]["rule"])}


def _handed_up(x: dict, here: Home) -> dict:
    title, *below = matter(x, here)
    by_keeper, order, left = x.get("by") == keeper.KIND, keeper.order_of(x), _left(x)
    return {"number": _counted(x["number"]), "at": _words(x.get("at") or ""), "by": keeper.KIND if by_keeper else "kernel",
            "order": f"#{order}" if order else None, "why": "" if not left else _words(left[2]) if by_keeper else _reason(left[2]),
            "command": _settles(x), "title": title, "below": below}


def _past_screen(e: dict) -> dict:
    return {"order": _words(f"#{e['target']}"), "title": _said(brief(e.get("title", ""), 80)), "round": _words(e.get("round") or ""), "hits": [
        {"kind": order_drafts.KIND_EN.get(r.get("category"), "?"), "text": _said(brief(r.get("sentence", ""), 160))} for r in e["screen"]]}


def _counted(number) -> int:
    if not decision.is_number(number):
        raise ValueError("a program that reads the inbox would take none of it")
    return number


def _number_of(record) -> int:
    try:
        return _counted(record["number"])
    except (KeyError, TypeError, ValueError):
        return 0


def _lost(what: str, record) -> tuple[str, list[Line]]:
    """(what to call a record that cannot be read, all of it as it is)."""
    number = record.get("number") if isinstance(record, dict) else None
    return (f"{what} {number} could not be read" if type(number) is int else f"{what} without a number could not be read",
            theirs(json.dumps(record, ensure_ascii=False, indent=1, default=str)))


def _lost_item(item, damage: str) -> dict:
    name, whole = _lost("Item", item)
    fields = item if isinstance(item, dict) else {}
    asked, run = fields.get("kind") == "question", fields.get("attempt")
    it = Shown(name, "Its record is damaged, so SIA cannot say what it asks.",
               (seen(damage) or "Do not answer it unless you can tell from the record what it asks. SIA may not take an answer to it.",),
               [Line(f"The record. {BY_AGENT}"), *whole])
    return {"number": _number_of(item), "kind": "question" if asked else "approval", "approval": None if asked else "other",
            "run": _words(run) if isinstance(run, str) else None, "order": None, "about": "" if asked else name, "triage": "",
            "change": None, "damaged": True, "title": Line(name), "below": it.below(), "printed": it.below()}


def _lost_decision(r) -> dict:
    return {"number": _number_of(r), "order": None, "run": None, "decision": _lost("Decision", r)[0],
            "about": _said(json.dumps(r, ensure_ascii=False, default=str)), "rule": ""}


def _lost_matter(x) -> dict:
    name, whole = _lost("Matter", x)
    return {"number": _number_of(x), "at": "", "by": "kernel", "order": None, "why": "", "command": _settles(x), "title": Line(name), "below": whole}


def _lost_approval(e) -> dict:
    return {"order": "An approval that could not be read", "title": _said(json.dumps(e, ensure_ascii=False, default=str)), "round": "", "hits": []}


def _items_printed(items: list[dict], decided: list[dict], held_up: str, beside: list[tuple[str, str]],
                   would: Mapping[int | str, dict]) -> list[list[Line]]:
    """The items that wait, what waits beside them, and what the triage agent decided itself: one part each. held_up: why no answer
    is taken now. would: what SIA would answer, by an item's number or by the command that settles what waits beside them."""
    head = f"{len(items)} item{'s wait' if len(items) > 1 else ' waits'} for you:" if items else \
        "" if beside else "Nothing is waiting for your answer or approval."
    parts = [[Line(x) for x in (head, seen(held_up)) if x]] if head or held_up else []
    for i in items:
        n, asked = i["number"], i["kind"] == "question"
        parts.append([Line(f"[Item {n}] {i['title'].words}"), *i["printed"]])
        if i["triage"] and n not in would:  # beside an advice it could only say that triage has no opinion
            parts[-1] += [Line(""), Line("SIA's first opinion (triage):"), Line(i["triage"], True)]
        if n in would:
            parts[-1] += [Line(""), *_would(would[n])]
        if n and not held_up:
            parts[-1].append(Line(f'Answer: sia answer {n} "your answer"' if asked else
                                  f'Accept: sia accept {n} ["note"]; reject: sia reject {n} "reason"'))
    if beside:
        wide = max(len(command) for command, _ in beside)
        parts.append([Line("These wait for you too:" if items else "Waiting for you:"),
                      *(line for command, what in beside for line in (Line(f"  {command:<{wide}}  {what}"), *_would(would.get(command), what)))])
    if decided:
        parts.append([Line(f"SIA decided these without asking you (the latest {len(decided)}; if you disagree, change one: "
                           'sia overrule <number> "reason"):'),
                      *(Line(f"[triage {r['number']}] {r['order'] + ' ' if r['order'] else ''}{r['decision']}: {r['about']}"
                             + (f" (Run {r['run']}; {r['rule']})" if r["run"] else "")) for r in decided)])
    return parts


def _would(advice: dict | None, order: str = "") -> list[Line]:
    """What SIA would answer; nothing without an advice. order: what the inbox calls an Order that is no item. The title there can
    be from before somebody changed it on GitHub, so the title that the advice is about is said when it is another one."""
    if advice is None:
        return []
    title = _words(advice["title"])
    to = f" to {title}" if order and title not in order else ""
    return [Line(f"SIA would say {advice['answer']}{to}."), *theirs(advice["why"])]


def _handed_up_printed(held: list[dict], would: Mapping[int | str, dict]) -> list[list[Line]]:
    """What the keeper, or the Kernel, handed up and nobody has read yet (ADR-0026)."""
    parts = [[Line(f"Matters handed up to you ({len(held)}, please look):")]] if held else []
    for x in held:
        parts.append([Line(f"[keeper {x['number']}] {x['title'].words}"), *x["below"], *_would(would.get(x["command"]), x["title"].words),
                      Line(f"Handed up {x['at']}. When you have read it: sia keeper read {x['number']} (or sia keeper read all)")])
    return parts


def _past_screen_printed(past: list[dict], total: int) -> list[list[Line]]:
    """What the keeper approved past word screen hits (ADR-0040): the latest 10 such Orders, each hit's category and the
    sentence it judged a mention, and how to undo one."""
    if not past:
        return []
    lines = [Line(f"Orders the keeper approved past word screen hits (keeper.screen agent; {total} in all, the latest "
                  "10). It judged each hit below a mention, not a request. If one was a request, "
                  + keeper.UNDO["approve"].removeprefix("If you disagree: ").format(n="<number>"))]
    for e in past:
        lines += [Line(f"{e['order']} {e['title']} (round {e['round']}):"), *(Line(f"  {h['kind']}: {h['text']}") for h in e["hits"])]
    return [lines]


def _left(x: dict) -> tuple[str, str, str] | None:
    """Of a matter about an Order: its number, its title, and why it was left to a person."""
    m = _HANDED_ORDER.fullmatch(_one_line(x["text"])) if x["key"].startswith("order:") else None
    return m.groups() if m else None


def matter(x: dict, here: Home = Home()) -> list[Line]:
    """One matter that the keeper, or the Kernel, handed up for a person to look at (keeper.escalate). Its title comes first."""
    words, by_keeper = _one_line(x["text"]), x.get("by") == keeper.KIND
    if left := _left(x):
        n, name, why = left
        changes_kernel = not by_keeper and bool(_CHANGES_KERNEL.search(why))
        return [Line(f"Approve this Order? {_named(f'#{n}', name)}"),
                *([Line(f"Why you are asked: {JUDGE} leaves this one to you. Its reason:"), *theirs(why)] if by_keeper else
                  [Line(f"Why you are asked: {JUDGE} did not decide this one. {_reason(why)}")]),
                Line(f"If you accept (sia approve {n}): the Order's text is fixed as it is then, and SIA works on it when its turn comes."
                     + (f" {here.kernel_change}" if changes_kernel else "")),
                Line(f"If you reject (sia order drop {n}): nothing is built."),
                Line(f"The Order's text is not here. Read #{n} on GitHub before you decide.")]
    return [Line(f"Please look at this: {_said(_start(words))}"),
            Line("Why you are asked: " + (
                "The keeper, which does SIA's routine checks, wants you to see this. The Kernel did not check what it says."
                if by_keeper else "The Kernel hands this to you. It can repeat what AI wrote.")), *theirs(words)]


# ====================================================================== one item

def shown(item: dict, run: dict | None = None, here: Home = Home()) -> Shown:
    """run: the record of the Run that asked, when it can be read; without it an item says less, never something else."""
    if not decision.readable(item) or not isinstance(item.get("attempt") or "", str):
        raise ValueError("no Kernel recorded this")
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
    once = order_drafts.without_draft(body, draft, line[2])

    def whole(lines: list[Line]) -> list[Line]:
        return [Line(f"The whole Order. {BY_AGENT}"), *lines, *([Line(""), Line("SIA's note on that round:"), *theirs(note)] if note else [])]
    return Shown(
        f"Approve this Order{' to change the Kernel' if changes_kernel else ''}? {_named(line[1], _whole_title(line[2], draft))}",
        " ".join([f"SIA chose this as its next work in {_run_name(item)}.", _who_decides(item["number"], why, draft, here),
                  *(["SIA's note on that round is at the end."] if note else [])]),
        (f"If you accept: {FIXED}{f' {here.kernel_change}' if changes_kernel else ''}",
         "If you reject: the Order is closed and nothing is built. SIA reads your reason when it next looks for work."),
        whole(theirs(body)), once=None if once is None else whole([*theirs(once), Line(ONLY_ONCE)]))


def _who_decides(number: int, why: str, draft: dict | None, here: Home) -> str:
    """Why a person is asked about a proposed Order. why: what stopped it when it was proposed; once the keeper had it, what
    came of that counts instead."""
    if number in here.keeper_left and number not in here.keeper_may:
        by_keeper, said = here.keeper_left[number]
        return f"{JUDGE} leaves this one to you. Its reason: {_said(said)}" if by_keeper else f"{JUDGE} did not decide this one. {_reason(said, draft)}"
    return f"{_reason(why, draft)} " + (f"{JUDGE} may approve or close it before you answer." if number in here.keeper_may
                                        else "Only a person can approve this one.")


def _after(run: str) -> str:
    return f"After that: {step.goes_on(f'once {run} has all its answers')}"


def _follow_up(item: dict, run: dict | None, here: Home) -> Shown:
    content, name = item["content"], _run_name(item)
    head, _, order = content.partition("\n\nThe Order, with its whole text:\n\n") if item.get("shows_orders") else ("", "", "")
    return Shown(
        f"Approve this follow-up Order? {_order_line(order.partition(chr(10))[0], item)}",
        " ".join([f"The review in {name} suggests this follow-up Order. It starts only after a yes.", *_kernels_note(head, item)]),
        (f"If you accept: {FIXED}",
         f"If you reject: the Order stays open and nobody works on it. Your reason goes to {name}.", _after(name)),
        _with_orders(item))


def _split(item: dict, run: dict | None, here: Home) -> Shown:
    content, name = item["content"], _run_name(item)
    orders = [x for x in content.split("\n")[1:] if _ORDER_LINE.fullmatch(x)]
    head = content.partition("\n\n")[0] if item.get("shows_orders") else ""
    return Shown(
        f"Approve {'this Order' if len(orders) == 1 else f'these {len(orders)} Orders'}, split from spec {_number(item)}? "
        + ", ".join(_order_line(x, item) for x in orders),
        " ".join([f"{name} split a spec into Orders. SIA starts on none of them before a yes.", *_kernels_note(head, item)]),
        ("If you accept: the text of each Order here is fixed as it stands, and SIA works on it when its turn comes.",
         f"If you reject: none of these Orders starts. Your reason goes to {name}.", _after(name)),
        _with_orders(item))


def _spec(item: dict, run: dict | None, here: Home) -> Shown:
    name = _run_name(item)
    head, _, body = item["content"].partition("\n")
    return Shown(
        f"Approve this spec? {_order_line(head, item)}",
        f"{name} wrote this spec, the plan that its Orders follow. It waits for your answer.",
        (f"If you accept: the spec's text is fixed as it stands here, and {name} works from it.",
         f"If you reject: the spec is not approved. Your reason goes to {name}.", _after(name)),
        [Line(f"The whole spec. {BY_AGENT}"), *theirs(body.strip("\n"))])


def _change(item: dict, run: dict | None, here: Home) -> Shown:
    name, asked = _run_name(item), item.get("change") or _change_in(item["content"], run)
    if asked:
        change = _compared(asked)
        full = [Line(f"Why the text should change. {BY_AGENT}"), *theirs(asked["reason"]), Line(""),
                Line("The whole Order after the change:"), *theirs(asked["after"])]
    else:
        change = {"approved": Changes((UNCLEAR,))}
        full = [Line(f"The reason, then the whole Order after the change. {BY_AGENT}"), *theirs(item["content"])]
    return Shown(
        f"Change this approved Order? {_named(_number(item), _worked_on(run))}",
        " ".join([f"{name} is working on this Order and asks to change its text. An approved Order changes only after a yes.", *_asked_again(asked)]),
        ("If you accept: the new text replaces the old one, with your note if you add one, and the work is reviewed against it.",
         f"If you reject: the Order stays as it was. Your reason goes to {name}.", _after(name)), full, change)


def _asked_again(asked: dict | None) -> list[str]:
    if not asked or asked["again"] is None:
        return []
    note = _said(asked["again"])
    return ["Asked again: somebody changed the Order before your last yes was carried out.",
            *([f"With that yes you wrote {note}. Write it again if it still counts."] if note else [])]


def _change_in(content: str, run: dict | None) -> dict | None:
    """The parts of a request that an older Kernel recorded as one text (order_ops.op_amend records them apart). None when the
    agent's words hold the line between the parts too: nobody guesses which one is real."""
    reason, _, after = content.partition(_CHANGED_TO)
    return {"reason": reason.partition(" reason: ")[2] or reason, "approved": (desks.order_of(run or {}) or {}).get("body"), "after": after,
            "again": None, "older": True} if content.count(_CHANGED_TO) == 1 else None


def _compared(asked: dict) -> dict[str, Changes]:
    """The new text with the approved one and, when somebody changed that since, with the one that stands there now."""
    approved, after, now = asked["approved"], asked["after"], asked.get("now")
    if approved is None:
        return {"approved": Changes((NOT_FOUND,))}

    def told(more: list[str], change: Changes) -> Changes:
        return replace(change, says=(*more, *change.says))
    out = {"approved": told([*([OLDER] if asked.get("older") else []), *([RENAMED.format(_said(asked["title"]))] if asked.get("title") else [])],
                            compare(approved, after))}
    if now is not None and not all(row.stays for row in compare(approved, now).rows):
        out["now"] = told([EDITED], compare(now, after))
    return out


def _listed(change: dict[str, Changes]) -> list[Line]:
    """What a yes changes, before anything that an agent says of it: the Order with the change in its place, line by line."""
    lines = []
    for of, x in change.items():
        lines += [Line(COMPARED[of]), *map(Line, x.says)]
        for far, some in groupby(x.rows, lambda row: row.far):
            rows = list(some)
            if far and len(rows) >= MIN_FOLDED:
                lines.append(Line(f"{len(rows)} lines stay as they are."))
            else:
                lines += [line for row in rows for line in _both(row)]
        lines.append(Line(""))
    return lines


def _both(row: Row) -> list[Line]:
    """The old line and the new one, which can look the same."""
    whole = _whole(row)
    alike = len(whole) == 2 and row.text(OUT).split() == row.text(IN).split()
    return [*(Line(x.text, True, x.how) for x in whole), *([Line(BLANKS_HERE)] if alike else [])]


def _whole(row: Row) -> list[Piece]:
    """The whole lines that a line of a change stands for, clean: one, or the old one and the new one."""
    if row.stays:
        return [Piece(STAYS, _clean(row.text(OUT)))]
    return [Piece(how, _clean(words)) for how, but in ((OUT, IN), (IN, OUT)) if (words := row.text(but)) is not None]


def _pieces(row: Row) -> list[list[Piece]]:
    """A line of a change by its pieces, clean. Where these do not make the clean lines again, it is the old line and the new one."""
    whole = _whole(row)
    if len(whole) == 1:
        return [whole]
    pieces = Row(tuple(Piece(x.how, _clean(x.text)) for x in row.pieces))
    return [[*pieces.pieces]] if [pieces.text(IN), pieces.text(OUT)] == [x.text for x in whole] else [[x] for x in whole]


def _clean(line: str) -> str:
    return theirs(line)[0].words if line else ""


def _as_data(change: dict[str, Changes]) -> list[dict] | None:
    """What a yes changes, for a program. Every word in the lines is an agent's."""
    return [{"of": of, "says": list(x.says), "lines": [
        {"far": row.far, "pieces": [{"how": piece.how, "text": piece.text} for piece in pieces]} for row in x.rows for pieces in _pieces(row)]}
        for of, x in change.items()] or None


def _already_done(item: dict, run: dict | None, here: Home) -> Shown:
    content = item["content"]  # all of it is the Kernel's: the claim holds numbers only (picking._done_ask)
    issue, by = (re.findall(r"#\d+", content.partition("\n")[0]) + ["", ""])[:2]
    return Shown(
        f"Close this Order as already done? {_named(issue, item.get('title') or '')}",
        f"When SIA looked for its next work in {_run_name(item)}, it judged that {by} already did this. The Kernel's records do not speak against it, "
        "but the Kernel left the closing to you.",
        (f"If you accept: the Kernel checks its records again. If they still allow it, it closes {issue} as not planned, "
         f"with a note that {by} did it.",
         f"If you reject: {issue} stays open, and SIA does not raise it again."),
        [Line("What the Kernel recorded:"), *_own(content)])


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
    full = [Line(f"The whole question. {BY_AGENT}"), *theirs(words)]
    ask = _picking_ask(item, run)
    if ask is not None:
        asks, why = _PICKING_ASKS.get(ask.get("kind"), ("Answer this question?", "asks you this."))
        return Shown(
            f"{asks} {_said(_start(ask.get('id') or words))}",
            f"SIA looked for its next work in {name} and {why}",
            ("If you answer: SIA reads your words when it next looks for work. The answer alone starts no work.",
             "Until you answer: SIA goes on with other work, and this matter stays as it is."), full)
    about = " ".join(x for x in (_asked_about(item, run), _said(_worked_on(run))) if x)
    return Shown(
        f"Answer this question{f' about {about}' if about else ''}? {_said(_start(words))}",
        f"{name} cannot go on without your answer.",
        (f"If you answer: {name} goes on with your words.",
         f"Until you answer: {name} waits. Waiting uses no time and no plan usage.", _after(name)), full)


# ====================================================================== the parts of a text

def seen(words: str) -> str:
    """The words as a person can read them. Written out are the characters nobody can see (kernel_line.visible), a long
    run of blanks, which would push the words after it out of sight or to the start of a row, and a pile of accents on
    one letter, which would paint over the lines around it."""
    if not (words.isascii() and words.replace("\t", " ").isprintable()):  # nearly every line is, and needs neither
        runs = ((stacked, "".join(run)) for stacked, run in groupby(kernel_line.visible(words), lambda c: unicodedata.category(c) in ("Mn", "Me")))
        words = "".join(f"[{len(run)} accents]" if stacked and len(run) > MAX_STACKED else run for stacked, run in runs)
    return re.sub(r"[ \t]{3,}", lambda m: m[0] if len(m[0].expandtabs(8)) <= MAX_BLANKS else f"[{len(m[0])} blank characters]", words)


def theirs(words: str) -> list[Line]:
    """An agent's words in lines of their own. One that speaks as the Kernel is said not to count (triage.said)."""
    words = _HIDDEN_BREAKS.sub(lambda m: kernel_line.visible(m[0]), words.replace("\r\n", "\n"))
    return [Line(seen(x), True) for x in triage.said(words or "(empty)").split("\n")]


def _own(words: str) -> list[Line]:
    """Words of the Kernel's own that hold none of an agent's."""
    return [Line(seen(x)) for x in words.split("\n")]


def _words(words) -> str:
    """The words on one line, clean."""
    return seen(triage.said(_one_line(words)))


def _said(words) -> str:
    """An agent's words inside a line of the Kernel's, between quote marks that they cannot end: every character in them
    that looks like one is a plain ', and so are two apostrophes side by side."""
    line, looks, base = _words(words), [], ""
    for c in line:
        accent = unicodedata.category(c)[0] == "M"
        base = base if accent else c
        looks.append(not base.isalnum() if accent else _looks_like_a_quote_mark(c))  # an accent on a letter belongs to it
    runs = ((quote, "".join(c for c, _ in run)) for quote, run in groupby(zip(line, looks), lambda x: x[1]))
    return f"“{''.join(chr(39) if quote and run not in _APOSTROPHES else run for quote, run in runs)}”" if line else ""


def _looks_like_a_quote_mark(c: str) -> bool:
    if c.isascii():
        return c in "\"'`"
    kind, name = unicodedata.category(c), unicodedata.name(unicodedata.normalize("NFC", c), "")
    return not _NO_QUOTE.search(name) and (kind in ("Sk", "Pi", "Pf") or bool(_QUOTE_NAMES.search(name)))


def _named(number: str, name: str) -> str:
    """#5 “Fix the parser”."""
    return " ".join(x for x in (number, _said(name)) if x)


def _order_line(line: str, item: dict) -> str:
    """The first line of an Order's or a spec's text, as the Kernel recorded it: its number, then its title."""
    m = _ORDER_LINE.fullmatch(line)
    return _named(m[1], m[2]) if m else _named(_number(item), line)


def _with_orders(item: dict) -> list[Line]:
    """The whole record of a request that holds Orders."""
    if not item.get("shows_orders"):
        return _unmarked(item, decision.TEXT_NOT_SHOWN)
    return [Line(BY_AGENT), *_recorded(item["content"], item)]


def _recorded(content: str, item: dict) -> list[Line]:
    """The lines of such a record. The Kernel put the mark on an agent's lines when it recorded them as they were
    (order_ops._as_shown). Here, and nowhere else, a mark is read back: it is taken off before the words are cleaned."""
    return [Line(seen(x[1:].removeprefix(" ")), True) if x.startswith(MARK[0]) else
            Line(_order_line(x, item) if _ORDER_LINE.fullmatch(x) else seen(x)) for x in content.split("\n")]


def _kernels_note(head: str, item: dict) -> list[str]:
    """What the Kernel itself says about such a request, below the first line of its record: why it asks again, say."""
    return [x.words for x in _recorded(head, item)[1:] if not x.by_agent and not _ORDER_LINE.fullmatch(x.words)]


def _unmarked(item: dict, note: str = "") -> list[Line]:
    """The whole record of a request that does not say which of its lines are an agent's: all of them are marked."""
    return [Line(f"What was asked, as it was recorded. {BY_AGENT}"), *theirs(item["content"]), *([Line(""), *_own(note)] if note else [])]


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
    """Where a draft gives no title, picking makes one from the first sentence of the deliverable (order_drafts.names); before,
    it cut the first line at 80 characters. Here such a title goes to the end of its sentence, and ends in "…" when the
    deliverable says more."""
    draft = draft or {}
    lines, start = _lines(str(draft.get("deliverable", ""))), name.removesuffix("…")
    if order_drafts.own_title(draft) or not (start and lines and lines[0].startswith(start)):
        return name
    return _sentence(lines[0], len(start), more=len(lines) > 1)


def _start(words: str) -> str:
    """The first sentence of what an agent wrote."""
    lines = [y for x in _lines(str(words)) if (y := re.sub(r"^#+(?: |$)", "", x))]  # "## Question", not "#420 is done"
    n = 1
    while n < len(lines) and len(" ".join(lines[:n])) < order_drafts.SHORT_TITLE:
        n += 1
    return _sentence(" ".join(lines[:n]), order_drafts.SHORT_TITLE, more=n < len(lines))


def _sentence(line: str, least: int, more: bool) -> str:
    """line up to the end of its first sentence of at least so many characters. more: words follow the line. It ends in
    "…" whenever words follow what is shown."""
    end = next((m.end() for m in order_drafts.SENTENCE_END.finditer(line) if m.end() >= least), len(line))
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
