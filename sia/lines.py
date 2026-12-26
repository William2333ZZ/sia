"""`sia lines`: shows the Lines of this home, station by station. Belongs to SIA's own part.

Reads only the data the Kernel gives the command (`data["lines"]`). The default Line is
built from sia/workflow.py. For any other Line the files from the data are written into
a temporary folder and sia/linepackage.py judges them. Nothing is changed.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from sia import linepackage, station as stationlib, workflow
from sia.definition import DefinitionError

DEFAULT_NAME = "default"
UNKNOWN_LINES = "The Kernel could not say which other Lines there are."
HINT = "`sia lines <name>` says what each station of a Line does."
NOT_INSTALLED = "This Line is not installed."

# The Kernel adds these two stations to every Line.
KERNEL_STATIONS = (("Check", "check"), ("Deliver", "install"))


def _display(name: str) -> str:
    text = name.replace("-", " ")
    return text[:1].upper() + text[1:]


def _join(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f" and {items[-1]}"


def _heading(line: dict) -> str:
    if line["is_default"]:
        projects = ["SIA itself"] + [p for p in line["projects"] if p != "SIA itself"]
        who = _join(projects)
    else:
        who = _join(line["projects"]) or "no project"
    return f"{line['name']}, for {who}"


def _clean(text: str) -> str:
    return " ".join(str(text).split())


def _lines_from_data(data):
    """The Line entries the Kernel gave, or None when it could not say."""
    if not isinstance(data, dict):
        return None
    raw = data.get("lines")
    if not isinstance(raw, list):
        return None
    entries = []
    for item in raw:
        if not isinstance(item, dict) or "name" not in item:
            continue
        name = item.get("name")
        if name is not None and (not isinstance(name, str) or not name):
            continue
        projects = item.get("projects")
        projects = [p for p in projects if isinstance(p, str) and p] if isinstance(projects, list) else []
        entries.append({"name": name, "projects": projects, "files": item.get("files")})
    return entries


def _write_files(root: Path, files) -> None:
    for item in files:
        if not (isinstance(item, (list, tuple)) and len(item) == 2 and all(isinstance(x, str) for x in item)):
            raise ValueError("The files of a Line must be [path, text] pairs.")
        rel, text = item
        target = (root / rel).resolve()
        if target == root or root not in target.parents:
            raise ValueError(f"A file of the Line is outside its folder: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _load_package(entry: dict):
    """(LinePackage, reason): reason is empty when the package loads."""
    files = entry["files"]
    if not isinstance(files, list) or not files:
        return None, NOT_INSTALLED
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _write_files(root, files)
            msg = {"project": {}, "line": {"name": entry["name"], "dir": str(root)}}
            return linepackage.load(msg), ""
    except DefinitionError as e:
        return None, str(e)
    except Exception as e:  # an unreadable file or bad shape from the data
        return None, str(e) or e.__class__.__name__


def _node_label(node, is_default: bool) -> str:
    base = (node.station or node.id) if is_default else node.id
    return _display(base)


def _purpose_of(node, library: dict) -> str:
    st = library.get(node.station) if node.station else None
    text = st.purpose if st is not None else (node.brief or "")
    return _clean(text)


def _review_sentence(node, nodes_by_id: dict, library: dict, is_default: bool) -> str:
    st = library.get(node.station) if node.station else None
    if st is None or not st.reviews:
        return ""
    if is_default:
        if node.reject_to:
            target_id, times = node.reject_to, node.max_reworks
        else:
            impl = next((n for n in nodes_by_id.values()
                         if n.kind == "agent" and n.role == workflow.IMPLEMENTER), None)
            if impl is None:
                return ""
            target_id, times = impl.id, workflow.MAX_RETURNS
    else:
        if not node.reject_to:
            return ""
        target_id, times = node.reject_to, node.max_reworks
    target = nodes_by_id.get(target_id)
    label = _node_label(target, is_default) if target is not None else _display(target_id)
    unit = "time" if times == 1 else "times"
    return f"It passes an issue on, or sends it back to {label}, {times} {unit} at most."


def _stations_of(defn, library: dict, is_default: bool) -> list[dict]:
    nodes = [n for n in defn.nodes if n.kind == "agent"]
    nodes_by_id = {n.id: n for n in defn.nodes}
    out = []
    for n in nodes:
        desc = _purpose_of(n, library)
        sentence = _review_sentence(n, nodes_by_id, library, is_default)
        if sentence:
            desc = f"{desc} {sentence}".strip() if desc else sentence
        out.append({"name": _node_label(n, is_default), "description": desc, "asks": list(n.criteria)})
    builtin = stationlib.default_library()
    for label, station_name in KERNEL_STATIONS:
        st = builtin.get(station_name)
        out.append({"name": label, "description": _clean(st.purpose) if st else "", "asks": []})
    return out


def _default_line(entries) -> dict:
    projects = []
    for entry in entries or []:
        if entry["name"] is None:
            projects = entry["projects"]
            break
    defn = workflow.DEFAULT_DEFINITION
    try:
        stations = _stations_of(defn, stationlib.default_library(), True)
        reason = ""
    except Exception as e:
        stations, reason = [], str(e) or e.__class__.__name__
    return {"name": DEFAULT_NAME, "projects": projects, "is_default": True,
            "purpose": _clean(defn.purpose), "stations": stations, "reason": reason}


def _other_line(entry: dict) -> dict:
    pkg, reason = _load_package(entry)
    if pkg is None:
        return {"name": entry["name"], "projects": entry["projects"], "is_default": False,
                "purpose": "", "stations": [], "reason": reason}
    return {"name": entry["name"], "projects": entry["projects"], "is_default": False,
            "purpose": _clean(pkg.defn.purpose),
            "stations": _stations_of(pkg.defn, pkg.library, False), "reason": ""}


def _all_lines(data) -> tuple[list[dict], bool]:
    entries = _lines_from_data(data)
    if entries is None:
        return [_default_line(None)], False
    lines = [_default_line(entries)]
    for entry in entries:
        if entry["name"] is not None:
            lines.append(_other_line(entry))
    return lines, True


def render_all(data=None) -> str:
    lines, known = _all_lines(data)
    if known:
        count = len(lines)
        plural = "Line" if count == 1 else "Lines"
        which = "it" if count == 1 else "one of them"
        out = [f"SIA has {count} {plural}. Each issue goes down {which}, from station to station."]
    else:
        out = [UNKNOWN_LINES]
    out.append("")
    for line in lines:
        out.append(_heading(line))
        if line["reason"]:
            out.append(f"  {line['reason']}")
        else:
            out.append("  " + " → ".join(s["name"] for s in line["stations"]))
        out.append("")
    out.append(HINT)
    return "\n".join(out)


def _render_line(line: dict) -> str:
    out = [_heading(line)]
    if line["reason"]:
        out.append(line["reason"])
        return "\n".join(out)
    if line["purpose"]:
        out.append(line["purpose"])
    out.append("")
    stations = line["stations"]
    names = [s["name"] for s in stations]
    prefix_width = max((len(f"{i}. ") for i in range(1, len(stations) + 1)), default=0)
    name_width = max((len(n) for n in names), default=0) + 2 if names else 0
    indent = " " * (prefix_width + name_width)
    for i, st in enumerate(stations, 1):
        prefix = f"{i}. ".ljust(prefix_width)
        out.append(f"{prefix}{st['name'].ljust(name_width)}{st['description']}".rstrip())
        if st["asks"]:
            out.append(f"{indent}This Line also asks:")
            out.extend(f"{indent}- {ask}" for ask in st["asks"])
    return "\n".join(out)


def render_one(wanted: str, data=None) -> tuple[str, int]:
    """(text, exit code)."""
    lines, _ = _all_lines(data)
    name = wanted.strip()
    line = next((ln for ln in lines if ln["name"] == name), None)
    if line is None:
        names = ", ".join(ln["name"] for ln in lines)
        return f'No Line is called "{name}". The Lines are: {names}.', 2
    return _render_line(line), 1 if line["reason"] else 0
