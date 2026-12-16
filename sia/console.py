"""sia console: draw SIA's state as one 3D factory floor.

The data is what the Kernel took through its read-only query (ADR-0015): data["progress"] and data["versions"], and
nothing else. The command writes one self-contained HTML file into data["output_dir"] and says where it is. It
changes nothing, starts no service, listens on no port and reaches no network.

The page is sia/console_page.html; the data reaches it as one JSON object in a script tag.

This module decides what the page shows: how many production lines there are, which of the seven stations an open
Run sits at, which finished Runs go to a line's shelf or bin, and where each line's digital worker stands and what
it is called. The page draws those decisions and makes none of its own, so the checks read out of the page the very
things a person sees drawn.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path

TEMPLATE = Path(__file__).with_name("console_page.html")
DATA_MARK = "/*SIA_DATA*/null/*SIA_DATA*/"   # what the template carries until the data is put in
MAX_BYTES = 1_000_000    # the Kernel takes an output file of at most 1 MB (ADR-0015)
MAX_RUNS = 200           # older Runs stay out of the page, and the page says so
MAX_TEXT = 400           # a longer text is cut with an ellipsis
MAX_LINES = 8            # more parallel seats than this are drawn as this many lines, and the command says so
SHELF_MAX = 20           # finished Runs one line keeps on its shelf
BIN_MAX = 8              # failed Runs one line keeps in its bin: two layers of four, under its rim

# The seven stations of a line, in the order a Run passes through them.
STATIONS = ("领料", "加工", "检验", "质检", "自检", "出厂", "交付")
INTAKE, WORK, REVIEW, CHECKS, SELF_CHECK, SWAP, WRAP = range(7)
# The stations at which the Kernel itself works while a Run is open.
KERNEL_STATIONS = {
    "candidate checks": CHECKS, "candidate check": CHECKS,
    "self change check": SELF_CHECK,
    "queued for the swap": SWAP,
    "wrap up": WRAP, "wrapup": WRAP,
}
# The stations at which a side of the Run works: the seat it names decides.
SIDE_STATIONS = (("implementer", WORK), ("reviewer", REVIEW))
NAMED_SIDES = ("implementer", "reviewer")   # the sides a seat or a Run may name a program for
# Which side works at a station; every other station is the Kernel's.
STATION_SIDES = {WORK: "implementer", REVIEW: "reviewer"}
# What the page draws each state and each side in. The page takes its colours from here.
KINDS = {
    "running": {"name": "进行中", "color": "#4ade80"},
    "waiting": {"name": "等待答复", "color": "#f59e0b"},
    "succeeded": {"name": "成功", "color": "#16a34a"},
    "failed": {"name": "失败", "color": "#ef4444"},
    "stopped": {"name": "停止或放弃", "color": "#9ca3af"},
}
SIDES = {
    "implementer": {"name": "实现方", "color": "#10b981"},
    "reviewer": {"name": "把关方", "color": "#4f46e5"},
    "kernel": {"name": "内核", "color": "#52525b"},
}
# The colour of a workpiece: a Run that waits for an answer is still in progress.
TONE_OF = {"waiting": "running", "running": "running", "succeeded": "succeeded", "failed": "failed",
           "stopped": "stopped"}
# The words of each way a Run ends. The first kind whose words show up wins.
ENDING_WORDS = {
    "succeeded": ("succeeded", "success", "merged", "completed", "complete", "done", "passed", "成功", "完成"),
    "failed": ("failed", "failure", "error", "broken", "失败"),
    "stopped": ("stopped", "abandoned", "given up", "given_up", "cancelled", "canceled", "halted", "停止", "放弃"),
}
WAITING_WORDS = ("waiting", "needs answer", "needs_answer", "answer needed", "answer_needed", "question",
                 "awaiting", "needs approval", "needs_approval", "inbox", "等待", "答复")
# How a seat or a program may be named in the data, whatever shape the Kernel wrote it in.
SIDE_KEYS = {"role", "seat", "slot", "lane", "side"}
SEAT_KEYS = ("index", "number", "seat", "slot", "name", "id")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def console(args, data):
    """Write the page and tell the person where it is."""
    notes = _notes(data)
    data = data if isinstance(data, dict) else {}
    output_dir = data.get("output_dir")
    if not isinstance(output_dir, str) or not output_dir:
        # The entry's own check runs every registered command with no output_dir (sia/tests/test_commands.py), and a
        # missing folder must not turn the command into a failure.
        print("The Kernel gave no output_dir, so there is nowhere to write the page.")
        return 0
    try:
        template = TEMPLATE.read_text(encoding="utf-8")
    except OSError as error:
        print(f"The page template {TEMPLATE.name} could not be read: {error}")
        return 1
    if DATA_MARK not in template:
        print(f"The page template {TEMPLATE.name} has no place for the data.")
        return 1
    page = _page(template, data)
    now = datetime.now().astimezone()
    if page is None:
        print("The state is too large for one page: the file would be over 1 MB. Nothing was written.")
        return 1
    folder = Path(output_dir)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    name = f"sia-console-{stamp}.html"
    target = folder / name
    serial = 2
    while target.exists():   # the Kernel never moves a file over one that exists
        name = f"sia-console-{stamp}-{serial}.html"
        target = folder / name
        serial += 1
    try:
        target.write_text(page, encoding="utf-8")
    except OSError as error:
        print(f"The page could not be written into {output_dir}: {error}")
        return 1
    print(f"{name} is in your current folder: open it in a browser, and run sia console again for a fresh page.")
    for note in notes:
        print(note)
    return 0


def _notes(data):
    """What the page will leave out, said plainly: the Kernel's data is not always in the shape the page reads."""
    if not isinstance(data, dict):
        return ["The Kernel gave no state to draw, so the page shows one empty line."]
    progress = data.get("progress")
    if not isinstance(progress, dict):
        return ["There is no progress data, so the page shows one empty line."]
    count = _capacity(progress.get("lines"))
    empty = f"{count} empty line" + ("" if count == 1 else "s")
    notes = []
    runs = progress.get("runs")
    if runs is None:
        notes.append(f"progress has no runs, so the page shows {empty}.")
    elif not isinstance(runs, (list, tuple)):
        notes.append(f"progress.runs is not a list, so the page shows {empty}.")
    elif not _runs(data):
        notes.append(f"There are no Runs yet, so the page shows {empty}.")
    for key in ("questions", "lines", "quota"):
        value = progress.get(key)
        if value is not None and not isinstance(value, (list, tuple)):
            notes.append(f"progress.{key} is not a list, so the page shows none of them.")
    seats = _seats(progress.get("lines"))
    if seats is None:
        notes.append("progress.lines names no parallel seats, so the page shows one line.")
    elif seats > MAX_LINES:
        notes.append(f"The first Line has {seats} parallel seats; the page shows the first {MAX_LINES} lines.")
    return notes


def _page(template, data):
    """The finished page, or None when even the smallest form is over the size the Kernel takes."""
    for cap in (MAX_RUNS, MAX_RUNS // 4, 0):
        page = _render(template, data, cap)
        if len(page.encode("utf-8")) <= MAX_BYTES:
            return page
    return None


def _render(template, data, cap):
    progress = data.get("progress") if isinstance(data.get("progress"), dict) else {}
    runs = _runs(data)
    runs.sort(key=lambda run: (_ms(run.get("started_at")) or math.inf, _number(run.get("number"))))
    dropped = max(len(runs) - cap, 0) if cap else len(runs)
    runs = runs[-cap:] if cap else []
    asked = _asked_runs(progress.get("questions"))
    scene = _scene(runs, progress.get("lines"), asked)
    payload = {
        "stations": list(STATIONS),
        "kinds": KINDS,
        "sides": SIDES,
        "runs": scene["runs"],
        "lines": scene["lines"],
        "questions": [_question_payload(q) for q in _list(progress.get("questions"))],
        "quota": _clean(progress.get("quota")),
        "versions": _clean(data.get("versions")),
        "dropped_runs": dropped,
        "focus": _focus(scene["runs"]),
    }
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return template.replace(DATA_MARK, data_json)


def _focus(items):
    """The Run the page starts on: the one at work that started last, else the last one to start."""
    if not items:
        return -1
    pool = [item for item in items if item["place"] == "station"] or items
    best = max(pool, key=lambda item: (item["start_ms"] if item["start_ms"] is not None else -1,
                                       item["number"] or 0))
    return next(index for index, item in enumerate(items) if item is best)


def _runs(data):
    progress = data.get("progress") if isinstance(data.get("progress"), dict) else {}
    return [run for run in _list(progress.get("runs")) if isinstance(run, dict)]


def _list(value):
    return list(value) if isinstance(value, (list, tuple)) else []


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


# ---------- the floor: where every Run sits and what every worker does ----------

def _scene(runs, lines, asked):
    """The Runs placed on the floor and one worker per line, from the data alone."""
    capacity = _capacity(lines)
    seats = _seat_programs(lines)
    items, own = [], []
    for run in runs:
        item, programs = _run_payload(run, asked)
        items.append(item)
        own.append(programs)
    _assign_lines(items, capacity, _seat_names(lines))
    on_line = [[] for _ in range(capacity)]
    for item in items:
        on_line[item["line"]].append(item)
    drawn = []
    for index in range(capacity):
        mine = on_line[index]
        shelf = sorted((item for item in mine if item["place"] == "shelf"),
                       key=lambda item: (item["tone"] != "succeeded", item["end_ms"] or 0, item["number"] or 0))
        bin_ = sorted((item for item in mine if item["place"] == "bin"),
                      key=lambda item: (item["end_ms"] or 0, item["number"] or 0))
        # Each place numbers its own work from zero: the page lays a shelf out by its own order and stacks a bin
        # by its own, and a bin must not inherit the numbers of the shelf beside it.
        left_out = _number_from_zero(shelf, SHELF_MAX)
        left_out_bin = _number_from_zero(bin_, BIN_MAX)
        current = _current(mine)
        drawn.append({
            "index": index,
            "worker": _worker(current, seats[index] if index < len(seats) else [],
                              own[items.index(current)] if current is not None else []),
            "shelf_left_out": left_out,
            "bin_left_out": left_out_bin,
            # One count plate for the whole shelf and one for the whole bin: what the plate says is decided here,
            # so a check reads the very words a person sees over the rack.
            "shelf_count": len(shelf),
            "bin_count": len(bin_),
            "shelf_plate": f"成品 {len(shelf)} 件",
            "bin_plate": f"废品 {len(bin_)} 件",
        })
    return {"runs": items, "lines": drawn}


def _number_from_zero(items, most):
    """Number the last `most` items from zero and draw them; return how many are left out."""
    kept, left_out = items[-most:], items[:-most]
    for order, item in enumerate(kept):
        item["order"], item["shown"] = order, True
    for item in left_out:
        item["order"], item["shown"] = 0, False
    return len(left_out)


def _run_payload(run, asked):
    """One Run as the page draws it: what it is, where its workpiece sits, and the programs it runs."""
    ending = _ending(run)      # what its status words say, when they say
    ended = ending is not None or _ms(run.get("ended_at")) is not None
    waiting = _waiting(run, asked)
    # What the panel says, and the colour of the workpiece. A Run that ended without saying how is kept with
    # the stopped ones.
    kind = (ending or "stopped") if ended else ("waiting" if waiting else "running")
    tone = TONE_OF[kind]
    place = "station" if not ended else ("bin" if tone == "failed" else "shelf")
    programs = _programs_of(run.get("programs"))
    return {
        "number": run.get("number") if isinstance(run.get("number"), (int, float)) else None,
        "id": _text(run.get("id")),
        "item": _text(run.get("item")),
        "title": _text(run.get("title")),
        "status": _text(run.get("status")),
        "status_plain": _text(run.get("status_plain")),
        "station": _text(run.get("station")),
        "role": _text(run.get("role")),
        "slot": _seat_text(run.get("slot")),
        "programs_text": _programs_text(programs),
        "started_at": _text(run.get("started_at")),
        "ended_at": _text(run.get("ended_at")),
        "ref": _text(run.get("ref")),
        "kind": kind,
        "tone": tone,
        "waiting": waiting,
        "place": place,
        "station_index": None if ended else _station_index(run),
        "line": 0,
        "order": 0,
        "shown": True,
        "start_ms": _ms(run.get("started_at")),
        "end_ms": _ms(run.get("ended_at")),
    }, programs


def _question_payload(question):
    if not isinstance(question, dict):
        return {"number": None, "run": None, "kind": "", "text": _text(question), "asked_at": ""}
    return {
        "number": question.get("number") if isinstance(question.get("number"), (int, float)) else None,
        "run": _clean(question.get("run")),
        "kind": _text(question.get("kind")),
        "text": _text(question.get("text")),
        "asked_at": _text(question.get("asked_at")),
    }


def _asked_runs(questions):
    """The Runs that have an open question, by id and by number, as text."""
    asked = set()
    for question in _list(questions):
        if isinstance(question, dict) and question.get("run") is not None:
            asked.add(str(question["run"]).lstrip("#"))
    return asked


def _status_words(run):
    return " ".join(_word(run.get(key)) for key in ("status", "status_plain"))


def _says(words, mark):
    """Whether the status words say a mark: an English mark as a whole word, a Chinese one anywhere.

    Whole words matter: 「abandoned」 holds 「done」, and a stopped Run must not pass for a finished one.
    """
    mark = _word(mark)
    if not mark:
        return False
    if re.search(r"[a-z0-9]", mark):
        return re.search(r"(?<![a-z0-9])" + re.escape(mark) + r"(?![a-z0-9])", words) is not None
    return mark in words


def _ending(run):
    """How a Run's status words say it ended, or None when they say nothing about it."""
    words = _status_words(run)
    for kind, marks in ENDING_WORDS.items():
        if any(_says(words, mark) for mark in marks):
            return kind
    return None


def _waiting(run, asked):
    """Whether a Run waits for a person: an open question, or a status that says so."""
    names = {str(run.get(key) or "").lstrip("#") for key in ("id", "number")} - {""}
    if names & asked:
        return True
    words = _status_words(run)
    return any(_says(words, mark) for mark in WAITING_WORDS)


def _station_index(run):
    """The station an open Run sits at: the Kernel's own station, else the one the side it names works at."""
    word = _word(run.get("station"))
    if word in KERNEL_STATIONS:
        return KERNEL_STATIONS[word]
    for key in ("role", "slot"):
        side = _word(run.get(key))
        for name, index in SIDE_STATIONS:
            if name in side:
                return index
    if word == "review":
        return REVIEW
    if word == "work":
        return WORK
    return INTAKE     # opened, and nobody has picked it up yet


def _current(mine):
    """The open Run a line's worker follows: the one that started last."""
    open_runs = [item for item in mine if item["place"] == "station"]
    if not open_runs:
        return None
    return max(open_runs, key=lambda item: (item["start_ms"] if item["start_ms"] is not None else -1,
                                            item["number"] or 0))


def _worker(current, seat, own):
    """The digital worker of a line: where it stands, which side it is and what its plate says.

    It is named after the program its own seat runs that side; a seat that names none falls back to the
    programs of the Run it works on, and then to the side itself.
    """
    if current is None:
        return {"station": INTAKE, "side": "kernel", "name": SIDES["kernel"]["name"], "state": "idle"}
    side = STATION_SIDES.get(current["station_index"], "kernel")
    name = SIDES[side]["name"]
    if side != "kernel":
        name = _program_for(seat, side) or _program_for(own, side) or name
    return {
        "station": current["station_index"],
        "side": side,
        "name": name,
        "state": "waiting" if current["waiting"] else "working",
    }


def _first_line(lines):
    """The Line the page draws: the first one the Kernel reports."""
    for line in _list(lines)[:1]:
        if isinstance(line, dict):
            return line
    return {}


def _capacity(lines):
    """How many production lines the page draws: the parallel seats of the first Line, at least one."""
    return max(1, min(_seats(lines) or 1, MAX_LINES))


def _seats(lines):
    """The parallel seats of the first Line: how many production lines the page draws."""
    value = _first_line(lines).get("capacity")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 1:
        return int(value)
    return None


def _seat_names(lines):
    """What the seats of the first Line are called, in order, as the page compares them with a Run's slot."""
    return [_word(_seat_text(seat)) for seat in _list(_first_line(lines).get("slots"))]


def _seat_programs(lines):
    """The programs of each seat of the first Line, in seat order: one line of the page per seat."""
    return [_programs_of(seat) for seat in _list(_first_line(lines).get("slots"))]


def _program_for(pairs, side):
    """The program a side runs, as the pairs name it."""
    for name, program in pairs:
        if name == side:
            return program
    return ""


def _programs_text(pairs):
    """「实现方 mcode · 把关方 codex」: every program, with the side that uses it when one is named."""
    return " · ".join(f"{SIDES[side]['name']} {program}" if side else program for side, program in pairs)


def _assign_lines(items, capacity, seats):
    """Give every Run its line: the seat its slot names, else the least busy line of its kind."""
    hints = [_slot_hint(item["slot"]) for item in items]
    numbers = [number for _, number in hints if number is not None]
    zero_based = 0 in numbers     # a slot numbered from zero says so; otherwise the first seat is number one
    loads = {place: [0] * capacity for place in ("station", "shelf", "bin")}
    for item, (text, number) in zip(items, hints):
        if number is not None:
            index = number if zero_based else number - 1
        elif text and text in seats:
            index = seats.index(text)
        else:
            load = loads[item["place"]]
            index = min(range(capacity), key=lambda seat: (load[seat], seat))
        index = max(0, min(index, capacity - 1))
        item["line"] = index
        loads[item["place"]][index] += 1


def _slot_hint(slot):
    """What a Run's slot says about its seat: the name it uses, and the number in it."""
    text = _word(slot)
    number = re.search(r"\d+", text)
    return text, (int(number.group()) if number else None)


def _programs_of(value):
    """Every program with the side that uses it, in the order they are named: [("implementer", "mcode"), ...]."""
    found = []
    _walk_programs(value, "", found)
    return found


def _walk_programs(node, side, found):
    """Read programs out of any shape: {"implementer": "mcode"}, {"role": ..., "program": ...}, "role: mcode",
    ["implementer", "mcode"]: a bare side word in a list names the side of the programs that follow it.
    """
    if isinstance(node, (list, tuple)):
        for item in node:
            named = _word(item) if isinstance(item, str) else ""
            if named in NAMED_SIDES:
                side = named      # a bare side word names the side of the programs that follow it
                continue
            _walk_programs(item, side, found)
        return
    if isinstance(node, dict):
        named = side
        for key, value in node.items():
            if _word(key) in SIDE_KEYS and _word(value) in NAMED_SIDES:
                named = _word(value)
        for key, value in node.items():
            word = _word(key)
            if word in NAMED_SIDES:
                _walk_programs(value, word, found)
            elif word not in SIDE_KEYS:
                _walk_programs(value, named, found)
        return
    if isinstance(node, bool) or not isinstance(node, (str, int, float)):
        return
    text = _text(node).strip()
    if not text or _word(text) in NAMED_SIDES:      # a side on its own names no program
        return
    parts = re.match(r"^([A-Za-z_-]+)\s*[:=]\s*(.+)$", text) or re.match(r"^([A-Za-z_-]+)\s+(.+)$", text)
    if parts and parts[1].lower() in NAMED_SIDES:
        _remember(found, parts[1].lower(), parts[2])
    else:
        _remember(found, side, text)


def _remember(found, side, program):
    if program and (side, program) not in found:
        found.append((side, program))


def _seat_text(value):
    """What a seat or a slot is called, whatever shape the Kernel wrote it in."""
    if isinstance(value, dict):
        for key in SEAT_KEYS:
            if key in value:
                return _seat_text(value[key])
        return ""
    return _text(value)


def _word(value):
    return str(value or "").lower().replace("_", " ").replace("-", " ").strip()


def _ms(value):
    """A time as milliseconds since the epoch, or None when there is none to read."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return int(moment.timestamp() * 1000)


def _text(value, limit=MAX_TEXT):
    """A text for the page: no link scheme (the page must point nowhere), no control characters, bounded."""
    if value is None:
        return ""
    text = str(value).replace("https://", "").replace("http://", "")
    text = CONTROL.sub("", text).strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _clean(value, depth=0):
    """Any other value of the data, with its texts made safe for the page."""
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if depth >= 4:
        return _text(value)
    if isinstance(value, dict):
        return {str(key): _clean(item, depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item, depth + 1) for item in value]
    return _text(value)
