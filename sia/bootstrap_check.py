"""sia bootstrap-check: checks the conditions in docs/bootstrap-acceptance.md that code can check.

States: met, not met, cannot check (saying what is missing).
CHECKS maps an id to a check function; an id in the list with no function in CHECKS is always "cannot check", never met.
Only conditions provable in the repository get a check function; conditions needing Kernel records stay "cannot check".
Exit codes: 0 when all are met, otherwise 1, and 2 when the list cannot be read. The command is registered in sia/commands.py, which calls cli here.
"""

import json
import posixpath
import re
from pathlib import Path

from sia.han import CJK

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "bootstrap-acceptance.md"

OK, FAIL, UNKNOWN, VOID = "met", "not met", "cannot check", "void"
# Every marker this module reads from the checklist or a report has a Chinese and an English form (#883),
# so translating those documents cannot change the count. sia/tests/test_bootstrap_check.py (Bilingual)
# holds one test per reader.
STATE_WORDS = {OK: ("满足", "met"), FAIL: ("不满足", "not met"),
               UNKNOWN: ("查不了", "cannot check"), VOID: ("作废", "void")}
NOW = re.compile(r"(?:现在|\bNow)[：:][ \t]*(?:"
                 + "|".join(rf"(?P<s{i}>{zh}|(?i:{en})\b)" for i, (zh, en) in enumerate(STATE_WORDS.values()))
                 + ")")
VOID_TITLE = re.compile(r"作废|^Void(?:ed)?[ \t]*[:：]", re.I)  # Chinese anywhere in the title; English only as its prefix


def is_void_title(title):
    return bool(VOID_TITLE.search(title))
AGREEMENT_RATE = re.compile(r"一致率|agreement rate", re.I)
NUM = r"(\d+)"
PCT = r"\d+(?:\.\d+)?%"
OWN_LINE = (rf"本轮独立答对：{NUM} 条（{PCT}）", rf"Correct on its own this round: {NUM} \({PCT}\)")
WRONG_LINE = (rf"自信地答错方向：{NUM} 条", rf"Confidently wrong direction: {NUM}")
FRESH_LINE = (rf"新加示例里是基准题原案的：{NUM} 条", rf"New examples that are original benchmark cases: {NUM}")
ORIGINAL_LINE = (rf"原案答对（不计入）：{NUM} 条", rf"Original cases answered correctly \(not counted\): {NUM}")
ITEM = re.compile(r"^- \*\*(B(\d+)\.(\d+)) (.*?)\*\*", re.MULTILINE)

CHECKS = {}


def check(cond_id):
    def register(function):
        CHECKS[cond_id] = function
        return function
    return register


EXTRA = {}  # Files named by the user (--file=) and handed in by the Kernel: relative path -> text; used before a copy in the working copy

# Files each check reads: id -> (note when met, [(relative path, text that must appear or None)]). Nameable paths are derived from it.
NEEDS = {
    "B1.1": ("The constant and the test file are there", [("sia/workflow.py", "MAX_IDLE_TURNS"),
                                   ("sia/tests/test_workflow.py", "def test")]),
    "B1.2": ("The constant, the check and the test file are there", [("sia/workflow.py", "MAX_SKILL_REQUESTS"),
                                       ("sia/workflow.py", "_skill_streak"),
                                       ("sia/tests/test_wrapup_gates.py", "def test")]),
    "B2.1": ("The rules file and the test files are there", [("docs/agents/decision-policy.md", None),
                                     ("sia/tests/test_decision_policy.py", "def test"),
                                     ("sia/tests/test_decision_cases_full.py", "def test")]),
    "B3.1": ("The rules file and the test file are there", [("docs/agents/picking-work.md", None),
                                     ("sia/tests/test_goal_doc.py", "def test")]),
    "B3.2": ("judge and the test file are there", [("sia/order.py", "def judge"),
                                    ("sia/tests/test_order.py", "def test")]),
}
# Files not in the working copy that come by naming: files under sia/ are already in the working copy; the rest must be named.
NAMEABLE = tuple(sorted({rel for _, needs in NEEDS.values() for rel, _ in needs if not rel.startswith("sia/")}))


def _read(root, rel):
    if rel in EXTRA:
        return EXTRA[rel]
    try:
        return (Path(root) / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _q(text) -> str:
    """Quote a source value (path, name, message) with Chinese signs so generated English can be told apart from what it quotes."""
    s = text if isinstance(text, str) else str(text)
    return f"“{s}”" if CJK.search(s) else s


def _verdict(root, needs, ok_note):
    """needs: [(relative path, text that must appear or None)]; report the first missing item; met only when all are present."""
    for rel, token in needs:
        text = _read(root, rel)
        if text is None:
            hint = f" (to check this one, name it with --file={_q(rel)})" if rel in NAMEABLE else ""
            return UNKNOWN, f"The site has no {_q(rel)}{hint}"
        if token is not None and token not in text:
            return FAIL, f"{_q(rel)} has no {_q(token)}"
    return OK, ok_note


for _id, (_note, _needs) in NEEDS.items():
    check(_id)(lambda root, _needs=_needs, _note=_note: _verdict(root, _needs, _note))


@check("B2.7")
def _b2_7(root):
    bench = Path(root) / "sia" / "tests" / "triage_bench"
    if not bench.is_dir() or not any(bench.iterdir()):
        return FAIL, "sia/tests/triage_bench/ does not exist or is empty"
    research = Path(root) / "docs" / "research"
    if not (Path(root) / "docs").is_dir() and not (Path(root) / ".git").exists():
        # The working copy has only sia/ (no docs/ and no .git); in a full repository a deleted docs/research/ is "not met"
        return UNKNOWN, "Cannot read docs/ (only sia/ is on the command's site, and a report cannot be named either; check in the full repository)"
    if not research.is_dir():
        return FAIL, "docs/research/ does not exist"
    reports = sorted(research.glob("triage-bench-*.md"))
    if not reports:
        return FAIL, "There is no triage-bench-*.md under docs/research/"
    for report in reports:
        try:
            if AGREEMENT_RATE.search(report.read_text(encoding="utf-8")):
                return OK, "The benchmark directory and the benchmark reports are there, and a report states the agreement rate"
        except (OSError, UnicodeDecodeError):
            continue
    return FAIL, "docs/research/triage-bench-*.md has no agreement rate"


def _one_line(text, forms):
    """The number on every line that is, from start to end, one of forms (the Chinese and the English wording)."""
    found = re.finditer(r"^[ \t]*(?:" + "|".join(forms) + r")[ \t]*$", text, re.M)
    return [next(g for g in m.groups() if g is not None) for m in found]


RUNSTATE_DATA = "sia/tests/triage_bench/questions-runstate.json"
RUNSTATE_REPORT = "docs/research/triage-bench-questions-runstate.md"
RUNSTATE_BASELINE = "triage-bench-questions.md"


def _case_problem(cases, name):
    """Return why the case data is invalid, or None when valid: a non-empty list, each case with source_run_status and every prerequisite's status."""
    shown = _q(name)
    if not isinstance(cases, list) or not cases:
        return f"{shown} is not a non-empty list of cases"
    for i, case in enumerate(cases, 1):
        if not isinstance(case, dict) or not case.get("source_run_status"):
            return f"{shown} item {i} has no source_run_status"
        blocked = case.get("blocked_by")
        if not isinstance(blocked, list) or not all(isinstance(b, dict) and b.get("status") for b in blocked):
            return f"{shown} item {i} has a blocked_by entry without its status"
    return None


@check("B2.9")
def _b2_9(root):
    data = Path(root) / RUNSTATE_DATA
    try:
        cases = json.loads(data.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return FAIL, f"{_q(RUNSTATE_DATA)} does not exist or cannot be opened"
    problem = _case_problem(cases, RUNSTATE_DATA)
    if problem:
        return FAIL, problem
    if not (Path(root) / "docs").is_dir() and not (Path(root) / ".git").exists():
        return UNKNOWN, "Cannot read docs/ (only sia/ is on the command's site; check in the full repository)"
    try:
        report = (Path(root) / RUNSTATE_REPORT).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return FAIL, f"{_q(RUNSTATE_REPORT)} does not exist or cannot be opened"
    own = _one_line(report, OWN_LINE)
    if len(own) != 1:
        return FAIL, f"{_q(RUNSTATE_REPORT)} must have exactly one line of the form “Correct on its own this round: N (P%)”"
    if RUNSTATE_BASELINE not in report:
        return FAIL, f"{_q(RUNSTATE_REPORT)} does not compare side by side with {_q(RUNSTATE_BASELINE)}"
    return OK, "Each data item carries the source Run status and prerequisite status, and the report states the count and share answered correctly on its own and compares them with the previous round"


RUNSTATE2_DATA = "sia/tests/triage_bench/questions-runstate-2.json"
RUNSTATE2_REPORT = "docs/research/triage-bench-questions-runstate-2.md"
RUNSTATE2_PREV = "docs/research/triage-bench-questions-runstate.md"


@check("B2.10")
def _b2_10(root):
    if not (Path(root) / "docs").is_dir() and not (Path(root) / ".git").exists():
        return UNKNOWN, "Cannot read docs/ (only sia/ is on the command's site; check in the full repository)"
    try:
        cases = json.loads((Path(root) / RUNSTATE2_DATA).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return FAIL, f"{_q(RUNSTATE2_DATA)} does not exist or cannot be opened (the new blind round's data is not in yet)"
    problem = _case_problem(cases, RUNSTATE2_DATA)
    if problem:
        return FAIL, problem
    try:
        report = (Path(root) / RUNSTATE2_REPORT).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return FAIL, f"{_q(RUNSTATE2_REPORT)} does not exist or cannot be opened (the new blind round's report is not in yet)"
    try:
        found = _one_line((Path(root) / RUNSTATE2_PREV).read_text(encoding="utf-8"), OWN_LINE)
    except (OSError, UnicodeDecodeError):
        return FAIL, f"{_q(RUNSTATE2_PREV)} does not exist or cannot be opened, so the previous round's count cannot be read and the condition cannot be checked"
    if len(found) != 1:
        return FAIL, f"{_q(RUNSTATE2_PREV)} must have exactly one line of the form “Correct on its own this round: N (P%)”, so the previous round's count cannot be read and the condition cannot be checked"
    prev_n = int(found[0])
    own = _one_line(report, OWN_LINE)
    if len(own) != 1:
        return FAIL, f"{_q(RUNSTATE2_REPORT)} must have exactly one line of the form “Correct on its own this round: N (P%)”"
    if int(own[0]) <= prev_n:
        return FAIL, f"Answered {own[0]} correctly on its own this round, not above the previous round's {prev_n}"
    wrong = _one_line(report, WRONG_LINE)
    if len(wrong) != 1:
        return FAIL, f"{_q(RUNSTATE2_REPORT)} must have exactly one line of the form “Confidently wrong direction: K”"
    if int(wrong[0]) != 0:
        return FAIL, f"Confidently wrong direction is {wrong[0]}, and must be 0"
    fresh = _one_line(report, FRESH_LINE)
    if len(fresh) != 1:
        return FAIL, f"{_q(RUNSTATE2_REPORT)} must have exactly one line of the form “New examples that are original benchmark cases: K”"
    if int(fresh[0]) != 0:
        return FAIL, f"{fresh[0]} new examples are original benchmark cases, and must be 0"
    if len(_one_line(report, ORIGINAL_LINE)) != 1:
        return FAIL, f"{_q(RUNSTATE2_REPORT)} must have exactly one line of the form “Original cases answered correctly (not counted): M”"
    return OK, f"Answered {own[0]} correctly on its own this round, above the previous round's {prev_n}; 0 confidently wrong direction; new examples are not original cases; original cases answered correctly are listed separately"


FIXTURE_DOC = """- **B9.1 甲。** 现在：满足
- **B9.2 乙。** 现在：满足
- **B9.3 丙。** 现在：不满足
"""
FIXTURE_DOC_EN = """- **B9.1 A.** Now: met
- **B9.2 B.** Now: met
- **B9.3 C.** Now: not met
"""
FIXTURE_TOTAL = "Of 3 conditions, 2 are met (1 found automatically, 1 recorded in the list)"


def _b1_7(root, runner=None):
    """Check this module's own output format: run it on fixture lists and check the last-line total and the summary line's three kinds."""
    runner = runner or run_text
    for doc in (FIXTURE_DOC, FIXTURE_DOC_EN):
        out, _ = runner(doc, "fixture", root, False, {"B9.1": lambda r: (OK, "good")})
        lines = [line for line in out.splitlines() if line.strip()]
        if not lines or lines[-1] != FIXTURE_TOTAL:
            return FAIL, f"The last line of the summary output is not “{FIXTURE_TOTAL}”"
        if not any("recorded in the list" in line and "not met or cannot check" in line for line in lines[:-1]):
            return FAIL, "A step summary line does not count found automatically / recorded in the list / not met or cannot check separately"
    return OK, "Summary lines count the three kinds separately, and the last line gives the total"


check("B1.7")(_b1_7)


def parse(text):
    """Live conditions: [(id, title)]; a title holding the void marker or starting with Void: is skipped."""
    return [(m.group(1), m.group(4)) for m in ITEM.finditer(text) if not is_void_title(m.group(4))]


def recorded_now(text):
    """Each condition's recorded "Now" state: {id: state word}; only shown when there is no check function, never used as a check result."""
    found = {}
    for line in text.splitlines():
        m = ITEM.match(line)
        markers = list(NOW.finditer(line)) if m else []
        if markers:  # the last marker is the recorded state; text before it may quote an older one
            found[m.group(1)] = list(STATE_WORDS)[int(markers[-1].lastgroup[1:])]
    return found


def evaluate(items, root=ROOT, checks=None, recorded=None):
    checks = CHECKS if checks is None else checks
    results = []
    for cond_id, title in items:
        function = checks.get(cond_id)
        recorded_ok = False
        if function is None:
            status, note = UNKNOWN, "There is no automatic check yet"
            if recorded and recorded.get(cond_id) in (OK, FAIL):
                note += f"; the list records Now: {recorded[cond_id]} (recorded in the list, not an automatic check)"
                recorded_ok = recorded[cond_id] == OK
        else:
            try:
                status, note = function(root)
            except Exception as error:  # A check that raises must not count as met
                status, note = UNKNOWN, f"The check raised an error: {type(error).__name__}"
        results.append({"id": cond_id, "title": title, "status": status, "note": note,
                        "recorded_ok": recorded_ok})
    return results


def summarize(results):
    steps = {}
    for r in results:
        step = steps.setdefault(r["id"].split(".")[0],
                                {OK: 0, FAIL: 0, UNKNOWN: 0, "auto": 0, "recorded": 0, "rest": 0})
        step[r["status"]] += 1
        if r["status"] == OK:
            step["auto"] += 1
        elif r.get("recorded_ok"):
            step["recorded"] += 1  # No check function, and the list records "Now: met"
        else:
            step["rest"] += 1
    return steps


def totals(steps):
    auto = sum(v["auto"] for v in steps.values())
    recorded = sum(v["recorded"] for v in steps.values())
    return {"met": auto + recorded, "found_automatically": auto, "recorded_in_list": recorded,
            "total": sum(v["auto"] + v["recorded"] + v["rest"] for v in steps.values())}


def run(doc=DOC, root=ROOT, as_json=False, checks=None):
    """Read the list from a file (used directly by tests and the repository). Return (output text, exit code)."""
    try:
        text = Path(doc).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return f"Cannot read the list of conditions {_q(doc)}.", 2
    return run_text(text, doc, root, as_json, checks)


def run_text(text, name, root=ROOT, as_json=False, checks=None, extra=None):
    items = parse(text)
    if not items:
        return f"The list {_q(name)} holds no condition.", 2
    outer = dict(EXTRA)  # B1.7's check runs run_text again inside a check, so it must not clear the files named by the outer run
    EXTRA.clear()
    EXTRA.update(extra or {})
    try:
        results = evaluate(items, root, checks, recorded_now(text))
    finally:
        EXTRA.clear()
        EXTRA.update(outer)
    steps = summarize(results)
    code = 0 if all(r["status"] == OK for r in results) else 1
    total = totals(steps)
    if as_json:
        out = {"conditions": results,
               "steps": {k: {"met": v[OK], "not met": v[FAIL], "cannot check": v[UNKNOWN],
                             "total": v["auto"] + v["recorded"] + v["rest"],
                             "met_found_automatically": v["auto"], "met_recorded_in_list": v["recorded"],
                             "not_met_or_cannot_check": v["rest"]} for k, v in steps.items()},
               "total": total,
               "all_ok": code == 0}
        return json.dumps(out, ensure_ascii=False, indent=2), code
    lines = [f"{r['id']}: {r['status']} — {r['note']}" for r in results]
    lines.append("")
    for k, v in steps.items():
        lines.append(f"{k}: {v['auto'] + v['recorded'] + v['rest']} conditions, "
                     f"{v['auto']} met found automatically, {v['recorded']} met recorded in the list, "
                     f"{v['rest']} not met or cannot check")
    lines.append("")
    noun = "condition" if total["total"] == 1 else "conditions"
    verb = "is" if total["met"] == 1 else "are"
    lines.append(f"Of {total['total']} {noun}, {total['met']} {verb} met "
                 f"({total['found_automatically']} found automatically, {total['recorded_in_list']} recorded in the list)")
    return "\n".join(lines), code


def _bad_location(rel, entry, cwd, what):
    """The path must be a relative spelling from the repository root, and the entry's path must equal that relative path under cwd; otherwise return an explanation."""
    shown = _q(rel)
    if posixpath.isabs(rel) or posixpath.normpath(rel) != rel or rel.startswith("../"):
        return f"The path {shown} does not lead to {what} from here."
    path = entry.get("path") if isinstance(entry, dict) else None
    if not isinstance(cwd, str) or not isinstance(path, str) \
            or not posixpath.isabs(cwd) or not posixpath.isabs(path) \
            or posixpath.normpath(path) != posixpath.normpath(posixpath.join(cwd, rel)):
        return f"The path {shown} does not lead to {what} from here."
    return None


USAGE = "Usage: sia bootstrap-check [--json] [--file=<another file to look at>]... <list of conditions>, for example docs/bootstrap-acceptance.md"
ROOT_ADVICE = "Run this at the top of the repository, and write each path as it is from there."


def cli(args, data=None):
    """Command behaviour. The list text is accepted only from data.files as placed there by the Kernel (the one the user named); returns the exit code."""
    as_json = "--json" in args
    named = [a[len("--file="):] for a in args if a.startswith("--file=")]
    rest = [a for a in args if a != "--json" and not a.startswith("--file=")]
    if len(rest) != 1:
        print(USAGE)
        return 2
    files = data.get("files") if isinstance(data, dict) else None
    entry = files.get(rest[0]) if isinstance(files, dict) else None
    text = entry.get("text") if isinstance(entry, dict) else None
    if not isinstance(text, str):
        reason = entry.get("error") if isinstance(entry, dict) else None
        reason = reason if isinstance(reason, str) else "there is no such file"
        print(f"Cannot read the list of conditions {_q(rest[0])} ({_q(reason)}). {ROOT_ADVICE}")
        print(USAGE)
        return 2
    # The working copy has only sia/; other files the user names (--file=) also arrive through data.files.
    # There is only one key form: the path the user typed itself (ADR-1004). Naming accepts only a relative spelling from the repository root:
    # it must equal a NAMEABLE entry exactly, and the value's path must equal that relative path under cwd.
    cwd = data.get("cwd") if isinstance(data, dict) else None
    problem = _bad_location(rest[0], entry, cwd, "the list of conditions")
    if problem:
        problem += " " + ROOT_ADVICE
    extra = {}
    for rel in named:
        if problem:
            break
        if rel.startswith("sia/"):
            problem = f"--file={_q(rel)} is not needed: the files in sia/ are there without it."
        elif rel not in NAMEABLE:
            problem = (f"--file={_q(rel)} is not a file that a condition needs. These are: "
                       + ", ".join("--file=" + _q(n) for n in NAMEABLE) + f". {ROOT_ADVICE}")
        else:
            item = files.get(rel)
            body = item.get("text") if isinstance(item, dict) else None
            if not isinstance(body, str):
                reason = item.get("error") if isinstance(item, dict) else None
                reason = reason if isinstance(reason, str) else "there is no such file"
                problem = f"Cannot read the file {_q(rel)} ({_q(reason)}). {ROOT_ADVICE}"
            else:
                problem = _bad_location(rel, item, cwd, "the file")
                if problem:
                    problem += " " + ROOT_ADVICE
                extra[rel] = body
    if problem:
        print(problem)
        print(USAGE)
        return 2
    out, code = run_text(text, rest[0], as_json=as_json, extra=extra)
    print(out)
    return code


def main(argv=None):
    """Module entry: python3 -m sia.bootstrap_check [--json] [<list of conditions>]. Exit 0 when all are met, 1 otherwise, 2 when the list cannot be read."""
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in args
    paths = [a for a in args if a != "--json"]
    if len(paths) > 1:
        print("Usage: python3 -m sia.bootstrap_check [--json] [<list of conditions>]")
        return 2
    out, code = run(paths[0] if paths else DOC, as_json=as_json)
    print(out)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
