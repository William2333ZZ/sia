"""The fixed form of a change note (work item #49). It belongs to SIA's own part; the Kernel only requires that a change note exists.

The caller passes the note object of the target description (sia/target.py): its sections, the section that starts
with a number, whether cost words are refused, and the headings that still count as aliases or as the old form.
The purpose is to keep "no error" apart from "tested" and to give later metrics commands data to sum by work item.
SIA's own note must not say what anything cost; a project's note may.
"""

import re

from sia.han import IDEOGRAPH_RANGES as _HAN

_HEAD = re.compile(r"^#{1,6}\s*(\S.*?)\s*$")
# The one rule for the "What changed" heading: parse uses it to recognize the heading.
# It recognizes "What changed", "What changed (...)", "What changed?", "What changed: text" and the old Chinese
# spelling with the same shapes; group(1) is the text after the colon on the heading line.
WHAT_HEADING = re.compile(r"^(?:改了什么|What changed)\s*(?:（[^）]*）|\([^)]*\))?\s*(?:[？?]|[：:]\s*(.*))?$", re.I)
WHAT = "What changed"


def _names(sections, aliases) -> dict:
    """Heading spelling -> section name: the section name itself and its aliases; case is ignored."""
    known = {s.casefold(): s for s in sections}
    known.update({a.casefold(): s for a, s in (aliases or {}).items() if s in sections})
    return known


def _heading_names(text):
    """The section names written on heading lines (the part before a colon) and whole headings, casefolded, to recognize old forms."""
    out = set()
    for line in str(text).splitlines():
        m = _HEAD.match(line)
        if not m:
            continue
        title = m.group(1)
        name = re.split(r"[:：]", title, maxsplit=1)[0]
        out.add(title.strip().casefold())
        out.add(name.strip().casefold())
    return out


def parse(text, sections, aliases=None):
    """Split by section headings and return {section name: body} (only the fixed sections are recognized).
    aliases: other heading spellings -> section name; a heading written with an alias counts as its section."""
    out, cur = {}, None
    known = _names(sections, aliases)
    for line in str(text).splitlines():
        m = _HEAD.match(line)
        if m:
            title, rest = m.group(1), ""
            w = WHAT_HEADING.match(title) if WHAT.casefold() in known else None
            if w:
                title, rest = WHAT, (w.group(1) or "").strip()
            name, _, tail = re.split(r"([:：])", title, maxsplit=1) if re.search(r"[:：]", title) else (title, "", "")
            if title.casefold() not in known and name.strip().casefold() in known:
                title, rest = name.strip(), tail.strip()
            cur = known.get(title.casefold())
            if cur:
                out.setdefault(cur, [])
                if rest:
                    out[cur].append(rest)
            continue
        if cur:
            out[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def problems(text, note):
    """Return the list of reasons the change note is not acceptable; an empty list means acceptable.
    note is the note object of the target description."""
    sections, num = tuple(note["sections"]), note["number_section"]
    aliases = note.get("aliases") or {}
    found = parse(text, sections, aliases)
    legacy = tuple(note.get("legacy") or ())  # a project's old delivery note has three sections and still counts
    used = _heading_names(text)
    new_names = {s.casefold() for s in sections}
    old_form = legacy and any(h.casefold() in used for h in legacy) and not (used & new_names)
    required = tuple(aliases.get(h, h) for h in legacy) if old_form else sections
    bad = [f'section "{s}" is missing' for s in required if s not in found]
    bad += [f'section "{s}" is empty' for s in required if s in found and not found[s]]
    if num and found.get(num) and not re.match(r"\s*\d+", found[num]):
        bad.append(f'"{num}" must start with a number')
    if note["forbid_cost"] and _COST.search(str(text)):
        bad.append("the change note must not say what anything cost")
    return bad


# Only an actual amount counts: $12 / ¥12, 12 USD / dollars / yuan (yuan and the word for a knife followed by a Han
# character do not count, so "2 yuan-group" is not a cost), or USD 12; Chinese numerals count too (ten yuan, five
# dollars). A bare "3 pieces" is a measure word ("split into 3 pieces") and does not count; durations such as
# "took 3 seconds" do not count either.
_NUM = r"(?:\d|[零〇一二两三四五六七八九十百千万])"
_COST = re.compile(
    rf"[$￥¥]\s*\d|{_NUM}\s*(?:美元|美金|USD|dollars?|bucks?|块钱|刀(?![{_HAN}]))|"
    rf"{_NUM}\s*元(?:钱|整)?(?![{_HAN}])|(?:美元|USD)\s*\d", re.I)
