"""What a change does to the text of an Order: both texts in one, line by line, with each line marked that goes out or comes in
(protected Kernel).

A person says yes or no by this, so it judges nothing and leaves nothing out: but for what comes in the lines are the old text,
and but for what goes out they are the new one. Whoever shows them may fold some away, though none that is not `far`. A far
line stays as it is, in a part of the Order in which nothing changes.

A change can still say something else of the lines below it: "Not needed now:" does. So a part is all that stands under its
heading, with the parts under deeper ones. Of what Markdown has, four things reach further, and then no line is far. What a
link or a footnote stands for may be anywhere in the text. A tag or a comment of HTML sleeps between backticks, and an odd
backtick in the line above wakes it: so one line that is not far and has one is enough, also when it stays. A code block and a
formula begin and end by a line of their own, so only a line that changes can move them. And no line is far where a text can
be read in two ways as to what stands under what.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from kernel.order_drafts import DRAFT_HEADINGS

# Beyond these a change is shown without looking for what is alike in it: more goes out and comes in than has to, and nothing is lost.
MAX_ALIKE = 50_000     # places where a line of the one text is a line of the other, from the first that changes to the last
MAX_LOOKS = 20_000_000  # lines of the old text there, times those of them that the new one has too: so many it looks at, at most
MAX_PAIRS = 1_000_000  # lines that go out times lines that come in there
MAX_IN_A_LINE = 2_500  # sentences of a line that goes out times sentences of one that comes in
SAME = "Nothing changes: each line stays as it is."
ONLY_BLANKS = "No word changes, only line breaks or blanks."
REACHES = ("The change has a mark in it that can reach into other parts of the Order, such as the start of a code block or of a hidden "
           "comment. So all of the Order is here.")
STAYS, OUT, IN = "stays", "out", "in"

_LINE_END = re.compile("\r\n?|\n")
_LEAD = re.compile(r"[ \t]*(?:(?:>|(?:[-*+]|\d{1,9}[.)])(?=[ \t]|$))[ \t]*)*")  # the quote marks and list marks that a line starts with
_BETWEEN_SENTENCES = re.compile(r"(?<=[.!?])([ \t]+)|(?<=[\u3002\uff01\uff1f])")
_WORD = re.compile(r"\w")
_HEADING = re.compile(r"(#{1,6})(?:[ \t]|$)")
_FENCE = re.compile(r"(`{3,})[^`]*|(~{3,}).*")
_BORDER = re.compile(r"```|~~~|\$\$")  # where a code block or a formula begins or ends
_TAG = re.compile(r"<[a-zA-Z/!?]")  # of HTML, or a comment
_REFERS = re.compile(r"\]:|\[\^")  # the address of a link; a footnote, or a word that has one
# What leaves open which lines stand under which heading: a tag, a comment, a formula or a heading without a blank at the start
# of a line, or a byte order mark, which GitHub drops at the start of a text; a heading or code that belongs to a list, a quote or
# something indented; and a heading that is underlined.
_OPEN = re.compile(r"<[a-zA-Z/!?]|\$\$|#{1,6}(?![#\d \t]|$)|\ufeff")
_OPEN_INSIDE = re.compile(r"#{1,6}(?![#\d])|```|~~~")
_UNDERLINE = re.compile(r"[ \t>]*(?:=+|-+)")


@dataclass(frozen=True)
class Piece:
    """Words of a line that stay, go out or come in (how)."""
    how: str
    text: str


@dataclass(frozen=True)
class Row:
    """A line of the old text, of the new one or of both, by its pieces. An empty one has a piece without words."""
    pieces: tuple[Piece, ...]
    far: bool = False

    @property
    def stays(self) -> bool:
        return all(x.how == STAYS for x in self.pieces)

    def text(self, but: str) -> str | None:
        """The line as the new text has it (but OUT) or the old one (but IN). None: that text does not have it."""
        left = [x.text for x in self.pieces if x.how != but]
        return "".join(left) if left else None


@dataclass(frozen=True)
class Changes:
    """says: what there is to say of the comparison."""
    says: tuple[str, ...] = ()
    rows: tuple[Row, ...] = ()


def compare(before: str, after: str) -> Changes:
    old, new = _lines(before), _lines(after)
    was, now = _levels(old), _levels(new)
    rows: list[tuple[Row, int, int]] = []  # with the level of the heading that the line is in the old text and in the new one; 0 for none
    for equal, i, j, m, n in _blocks(old, new):
        if equal:
            rows += [(_whole(STAYS, new[y]), now[y], now[y]) for y in range(m, n)]
        else:
            rows += [(row, 0 if x is None else was[x], 0 if y is None else now[y]) for row, x, y in _replaced(old, new, i, j, m, n)]
    changed = [row for row, _, _ in rows if not row.stays]
    reaches = _have(changed, _BORDER, _TAG, _REFERS)
    far = set() if reaches or _in_doubt(old) or _in_doubt(new) else _far(rows)
    says = SAME if not changed else REACHES if reaches else ONLY_BLANKS if before.split() == after.split() else ""
    return Changes((says,) if says else (), tuple(Row(row.pieces, at in far) for at, (row, _, _) in enumerate(rows)))


def _have(rows: Iterable[Row], *marks: re.Pattern[str]) -> bool:
    return any(mark.search(row.text(but) or "") for row in rows for but in (OUT, IN) for mark in marks)


def _lines(text: str) -> list[str]:
    """Without the blanks at the end of a line, and without empty lines before and after the text."""
    lines = [x.rstrip(" \t") for x in _LINE_END.split(text)]
    words = [n for n, x in enumerate(lines) if x]
    return lines[words[0]:words[-1] + 1] if words else []


def _in_doubt(lines: list[str]) -> bool:
    """Whether the text can be read in two ways as to what stands under what, or has something in it that works in all of it."""
    for above, line in zip(["", *lines], lines):
        lead = _LEAD.match(line).end()
        if _OPEN.match(line, lead) or lead and _OPEN_INSIDE.match(line, lead) or above and _UNDERLINE.fullmatch(line) or _REFERS.search(line):
            return True
    return False


def _levels(lines: list[str]) -> list[int]:
    """The level of the heading that each line is; 0 for none. In code there is none."""
    out, code = [], ""
    for line in lines:
        heading, fence = _HEADING.match(line), _FENCE.fullmatch(line)
        out.append(len(heading[1]) if heading and not code else 0)
        if fence and not code:
            code = fence[1] or fence[2]
        elif fence and line.startswith(code) and not line.strip(code[0]):
            code = ""
    return out


def _blocks(old: list[str], new: list[str]) -> list[tuple[bool, int, int, int, int]]:
    """(whether they are the same, from where to where in the old text, from where to where in the new one)."""
    def alike(a: list[str], b: list[str]) -> int:
        return next((n for n, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    head = alike(old, new)
    tail = alike(old[head:][::-1], new[head:][::-1])
    a, b = old[head:len(old) - tail], new[head:len(new) - tail]
    there = Counter(b)
    both = [there[x] for x in a if x in there]
    between = (difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if sum(both) <= MAX_ALIKE and len(a) * len(both) <= MAX_LOOKS else
               [("replace", 0, len(a), 0, len(b))])
    return [(True, 0, head, 0, head), *((kind == "equal", *(head + x for x in place)) for kind, *place in between),
            (True, len(old) - tail, len(old), len(new) - tail, len(new))]


def _whole(how: str, line: str) -> Row:
    return Row((Piece(how, line),))


def _replaced(old: list[str], new: list[str], i: int, j: int, m: int, n: int) -> list[tuple[Row, int | None, int | None]]:
    """The lines old[i:j] go out, and new[m:n] come in: (what is shown, which old line it is, which new one). Two that have a
    sentence in common are one line in which something changes."""
    few = (j - i) * (n - m) <= MAX_PAIRS
    left = [(y, x := _sentences(new[y]), _said(x)) for y in range(m, n)] if few else []
    out = []
    for x in range(i, j):
        mine = _sentences(old[x])
        said = _said(mine)
        place = next((at for at, (_, some, words) in enumerate(left) if not said.isdisjoint(words) and len(mine) * len(some) <= MAX_IN_A_LINE), None)
        if place is None:
            out.append((_whole(OUT, old[x]), x, None))
            continue
        y, some, _ = left[place]
        out += [*((_whole(IN, new[at]), None, at) for at in range(m, y)), (_changed(mine, some), x, y)]
        m, left = y + 1, left[place + 1:]
    return [*out, *((_whole(IN, new[at]), None, at) for at in range(m, n))]


def _changed(old: list[str], new: list[str]) -> Row:
    pieces = []
    for kind, i, j, m, n in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        some = [(STAYS, new[m:n])] if kind == "equal" else [(OUT, old[i:j]), (IN, new[m:n])]
        pieces += [Piece(how, "".join(x)) for how, x in some if "".join(x)]
    return Row(tuple(pieces))


def _said(sentences: list[str]) -> frozenset[str]:
    """Those with a word in them, but for the marks in front. How many blanks stand between the words does not matter."""
    return frozenset(" ".join(x.split()) for x in sentences[1:] if _WORD.search(x))


def _sentences(line: str) -> list[str]:
    """The marks that a line starts with, then its sentences and the blanks between them. Together they are the line."""
    lead = _LEAD.match(line).end()
    return [line[:lead], *filter(None, _BETWEEN_SENTENCES.split(line[lead:]))]


def _far(rows: list[tuple[Row, int, int]]) -> set[int]:
    """The places of the lines that are far. The part in which a line changes goes on until a heading that stays and is not
    deeper than the one that the line is or stands under. The headings above it are not far either. SIA's draft as data stands
    in the middle of a text and belongs to no part of it: only a change of its own is near, and the part goes on below it.
    With a tag in a line that is not far, none is."""
    far, path, reach = set(range(len(rows))), [], None  # reach: the level of that heading, as long as the part goes on
    changed = _changed_under(rows)
    starts = [0, *(at for at, (row, level, _) in enumerate(rows) if level and row.stays), len(rows)]
    for start, end in zip(starts, starts[1:]):
        level = rows[start][1] if start < end else 0
        path = [*(x for x in path if x[0] < level), (level, start)] if level else []
        copy = level and rows[start][0].text(OUT) in DRAFT_HEADINGS
        here = [x for x in changed[start:end] if x is not None]
        reach = min([*here, *([reach] if reach is not None and reach < level else [])], default=None)
        if here or reach is not None and not copy:
            far -= {*range(start, end), *(at for _, at in path)}
    return set() if _have((row for at, (row, _, _) in enumerate(rows) if at not in far), _TAG) else far


def _changed_under(rows: list[tuple[Row, int, int]]) -> list[int | None]:
    """For each line that changes the level of the heading that it is or stands under, 0 for none; the higher one, where the
    two texts differ. None: it stays. Words change too when they come to stand under another heading."""
    out, above = [], {IN: (-1, 0), OUT: (-1, 0)}  # of the old text and of the new one: (the place of the last heading, its level)
    for at, (row, was, now) in enumerate(rows):
        above |= {but: (at, level) for but, level in ((IN, was), (OUT, now)) if level}
        stays = row.stays and (above[IN] == above[OUT] or not row.text(OUT))
        out.append(None if stays else min(level for but, (_, level) in above.items() if row.text(but) is not None))
    return out
