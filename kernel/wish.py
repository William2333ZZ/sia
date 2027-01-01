"""What a person wants, in their own words, made into an issue (protected Kernel, ADR-0055): `sia order write`, for SIA's page.

One call gives the next entry of a talk: a draft of the issue, or the one question that only the person can answer. SIA keeps
no talk between two calls, and a draft is only a text: whoever files it does so as before.

What a person, a project and a model wrote is data here. What goes to the model stands between marks that no text can close,
and what comes back is a title and a body, or a question, and nothing else. The person's words stand in no command line, in no
environment and in no event. They are in the folder of the call, which goes as those of the keeper's rounds go. A program that is
asked has them in its folder under run/ too, which goes when the call is over, or with a later wish when the call was killed.
MiniMax Code alone keeps them: its conversations are in a data folder of its own (mcode.data_dir), where SIA deletes nothing.
"""

from __future__ import annotations

import html
import json
import re
import shlex
import shutil
import sys
import time
from collections import Counter
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace

from kernel import (agents, calls, candidate_checks, desks, gates, keeper, launcher, login_check, merge, ownership, plan_usage,
                    project_tree, projects, step, supply, triage, version_flow)
from kernel.limits import ConfigError, refusal_reason
from kernel.records import brief
from kernel.runs import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, Refused
from kernel.workflow_host import json_object

KIND, BEGINS = "wish", "w-"
RULES = Path(__file__).with_name("wish_rules.md")
SHAPES = (("text",), ("question",), ("title", "body"))  # of an entry: the person's words, SIA's question, SIA's draft
INPUT_BYTES, ENTRIES = 64 * 1024, 20
TOO_LONG = "This talk has grown longer than SIA can read, so begin a new one."
LONGEST = {"question": 1_000, "title": 200, "body": 20_000}  # characters, of what a model answers
MARKS = {"text": "the_person_says", "question": "you_asked", "title": "draft_title", "body": "draft_body"}
JOINERS = "\u200c\u200d"  # Persian and some scripts of India are misspelled without them, and some emoji fall apart
FILES, FILES_CHARS, README_CHARS, ISSUES, LINE_CHARS = 400, 40_000, 6_000, 60, 200
ASK_SECONDS, PROGRAM_SECONDS, LEFT_SECONDS = 180, 600, 3600
MATTER = "wish.md"
PROMPT = f"Read {MATTER} in this folder and do what it says. Your last message is the whole answer: the one JSON object that it asks for."


# ====================================================================== the talk

def wrong(entry, shapes=SHAPES) -> str:
    """Why this is no entry of a talk; "" when it is one."""
    if not isinstance(entry, dict) or set(entry) not in map(set, shapes):
        return "it is not " + " or ".join("{" + ", ".join(f'"{x}": "..."' for x in shape) + "}" for shape in shapes)
    return next((f"its {name} is no text" for name, said in entry.items() if not isinstance(said, str)), "")


def read_input(data: bytes) -> tuple[str | None, list[dict]]:
    """(the name of the Line that the wish is about or None, the talk). A draft counts as the person has made it: only a model's is held
    to LONGEST."""
    if len(data) > INPUT_BYTES:
        raise Refused(TOO_LONG)
    found = json_object(data.decode("utf-8", "replace")) or {}
    line, talk = found.get("line"), found.get("talk")
    if set(found) != {"line", "talk"} or not isinstance(line, str | None) or not isinstance(talk, list):
        raise Refused('What came in is not {"line": null or "...", "talk": [...]}.')
    if len(talk) > ENTRIES:
        raise Refused(TOO_LONG)
    for number, entry in enumerate(talk, 1):
        if why := wrong(entry):
            raise Refused(f"Entry {number} of the talk cannot be read: {why}.")
        if "title" in entry:
            entry["title"] = " ".join(entry["title"].split())
    if not talk or not talk[-1].get("text", "").strip():
        raise Refused("There is nothing to write about: the talk has to end with what the person says.")
    return line, talk


def _shown(text: str) -> str:
    """keeper.clean with the JOINERS left in. It takes them out, because whoever approves has to see through what is hidden."""
    return "".join(x if x in JOINERS else keeper.clean(x, len(x), lines=True) for x in re.split(f"([{JOINERS}])", text))


def read_answer(said: str) -> tuple[dict | None, str]:
    """(the entry of the talk that a model's answer is, ""), or (None, what is wrong with it)."""
    found = json_object(said)
    if found is None:
        return None, "it is not one JSON object and nothing else"
    if why := wrong(found, SHAPES[1:]):
        return None, why
    found = {name: _shown(text).strip() for name, text in found.items()}
    for name, text in found.items():
        if not keeper.clean(text):
            return None, f"its {name} is empty"
        if len(text) > LONGEST[name]:
            return None, f"its {name} is longer than {LONGEST[name]} characters"
        if name == "title" and len(text.splitlines()) > 1:
            return None, "its title is longer than one line"
    return found, ""


# ====================================================================== what the model gets

def marked(name: str, text: str, limit: int = INPUT_BYTES) -> str:
    """This text as data: cut to limit, and nothing in it can close the mark."""
    shown = _shown(text)
    return f"<{name}>\n{html.escape(shown[:limit] + '…' * (len(shown) > limit), quote=False)}\n</{name}>"


def matter(project: list[tuple[str, str, int]], line: str | None, talk: list[dict]) -> str:
    """project: (a mark, its text, its limit) for each part (about)."""
    parts = [marked(*part) for part in project if part[1]]
    if line:
        parts.append(marked("the_wish_is_about_the_line", line, LINE_CHARS))
    parts += [marked(MARKS[x], entry[x]) for entry in talk for x in MARKS if x in entry]
    return "\n".join(parts)


def about(k, name: str | None) -> list[tuple[str, str, int]]:
    """What SIA has of this project, or of itself, on this computer. Nothing is asked of the network."""
    if name is None:
        store, asked = version_flow.store(k), k.config.raw().get("decision_maker") or {}
        number = store.current()
        tree = ownership.KERNEL_SOURCE if number is None else store.tree(number)
        files = ownership.seed_files() if number is None else list(merge.files(tree))
        goal = triage.doc_text(tree / (asked.get("goal") or triage.GOAL_DOC))
        readme, tests = triage.doc_text(ownership.KERNEL_SOURCE / "README.md"), shlex.join(candidate_checks.CHECK_COMMAND)
    else:
        p = projects.registered(k)[name]
        repo, at = ((project_tree.local_copy(k, name), f"refs/heads/{p.branch}") if p.here else
                    (project_tree.mirror_at(k, name), f"refs/remotes/origin/{p.branch}"))
        goal, tests, files, readme = p.goal, p.check_text if p.has_tests else "It has no tests yet.", [], None
        with suppress(ConfigError):  # SIA has no commit of it yet
            files = project_tree.files_in(repo, at)
            if found := [f for f in files if "/" not in f and f.lower().startswith("readme")]:
                readme = project_tree.text_behind(repo, at, min(found, key=len))
    files.sort(key=lambda f: (f.count("/"), f))  # those at the top say most of what it is
    return [("project_name", name or "SIA", LINE_CHARS), ("project_goal", goal or "", projects.MAX_GOAL),
            ("test_command", tests, LINE_CHARS), ("files", "\n".join(map(project_tree.show, files[:FILES])), FILES_CHARS),
            ("readme", readme or "", README_CHARS),
            ("open_issues", "\n".join(_open_issues(k, name)[-ISSUES:]), ISSUES * (LINE_CHARS + 20))]


def _open_issues(k, name: str | None) -> list[str]:
    """Of a queue on GitHub, which is not asked here, SIA knows those that had a yes."""
    p = projects.registered(k)[name] if name is not None else None
    own, desk = p and p.own_queue, desks.orders_of(k, p) if p else desks.sia(k)
    if desk.here:
        found = [(i["number"], i["title"]) for i in desk.gh.list_issues() if i["state"] == "open" and desk.project_of(i["labels"]) == name]
    else:
        found = [(n, rec["lock"].get("title") or "") for n, rec in desk.items.load([]).items() if rec.get("lock") and
                 (rec.get("approved") or rec.get("failed") or rec.get("held")) and (own or rec["lock"].get("project") == name)]
    return [f"#{n} {brief(title, LINE_CHARS)}" for n, title in found]


# ====================================================================== asking

def write(k, project: str | None, line: str | None, talk: list[dict]) -> tuple[int, dict]:
    """(the exit code, the next entry of the talk or {"why": ...})."""
    _clear_left(k)
    cfg, team = k.config.startable(k)
    program, why = _free(k, team)
    if not program:
        return EXIT_FAILED, {"why": why}
    text, ws = matter(about(k, project), line, talk), _folder(k)
    a = {"id": ws.name, "kind": KIND, "agent_pgid": None, "log_dir": str(ws / "log")}
    began, tokens, entry = time.monotonic(), Counter(), None
    try:
        for number in ("1", "2"):
            asked = time.monotonic()
            ending, result = _ask(k, a, ws / number, cfg, team.adapters[program], program, text)
            tokens.update(result.tokens or {})
            gates.call_ended(k, program, ending, result, time.monotonic() - asked)
            if result.stop is not None and program not in gates.exhausted_until(k).keys() | login_check.held(k).keys():
                step.hold(k, a, program, result, launcher.TRIAGE)  # what a Run put on record meanwhile stays as it is
            if ending != "ok":
                why = _no_answer(program, ending, result)
                break
            entry, problem = read_answer(result.output)
            if entry:
                break
            why = f"{supply.program(program).plain} gave no draft and no question that SIA can read, twice. Try it again."
            text += (f"\n{marked('your_last_answer', result.output, LONGEST['body'])}\n\nYour last answer cannot be read: {problem}. "
                     "Answer once more, with the one JSON object and nothing else.")
    finally:
        shutil.rmtree(k.home / "run" / a["id"], ignore_errors=True)  # the program's copy of itself and its record of the talk
    k.record.event("wish_written", None, program=program, model=result.model or None, seconds=round(time.monotonic() - began, 2),
                   tokens=dict(tokens), came="failed" if entry is None else "question" if "question" in entry else "draft", project=project)
    return (EXIT_FAILED, {"why": why}) if entry is None else (EXIT_OK, entry)


def _clear_left(k) -> None:
    """A call that was killed, by a power cut for example, left the program's folder with the talk in it. No wish lasts an hour."""
    for left in (k.home / "run").glob(f"{BEGINS}*"):
        with suppress(OSError):  # another wish does the same just now
            if time.time() - left.stat().st_mtime > LEFT_SECONDS:
                shutil.rmtree(left, ignore_errors=True)


def _free(k, team) -> tuple[str, str]:
    """(the first program of the home's seats that nothing holds back, ""), or ("", why the first of them is held back). A call of one that
    is held back would be refused, and what is on record for the work beside this would move with it."""
    whys = []
    for name, adapter in team.adapters.items():  # in the order of the seats
        plain, until = supply.program(name).plain, gates.exhausted_until(k).get(name)
        if until:
            why = f"{plain} said that its plan is used up, or that it gets too many requests."
        elif capped := adapter.capped(k, ""):
            why, until = capped.why, capped.until
        elif name in login_check.held(k) and not k.login_works(adapter):  # one look, as before each call of a Run (step.login_holds)
            why = f"The login of {plain} does not work: {login_check.said(k, name)}. {' '.join(login_check.what_to_do(k, name).split())}"
        else:
            return name, ""
        whys.append(" ".join(filter(None, (why, _again(until)))))
    return "", "It was stopped." if k.stop_requested() else whys[0]


def _again(until: float | None) -> str:
    return f"Try it again at about {plan_usage.when(until).strip()}." if until else ""


def _folder(k) -> Path:
    """An empty folder for this call, the last by its name also after the clock was put back, because only the last ones are kept. Two can
    begin in the same second. The name is as short as that of a Run's: the way to the model gateway goes through a folder of this name,
    and a socket's path may only be so long."""
    parent = k.home / "work" / KIND
    had = [int(n) for p in parent.glob(f"{BEGINS}*") if (n := p.name.removeprefix(BEGINS)).isdecimal()]
    at = max([int(time.time()), *(n + 1 for n in had)])
    while True:
        ws = parent / f"{BEGINS}{at}"
        try:
            ws.mkdir(parents=True)
            break
        except FileExistsError:
            at += 1
    keeper.prune(parent, BEGINS)
    return ws


def _ask(k, a: dict, ws: Path, cfg, adapter, program: str, text: str) -> tuple[str, agents.CallOutcome]:
    """One request to the model where SIA can put it by itself, else one call of the program in the sandbox. Both get the same words.
    ws: a folder that is not there yet. The Kernel stands in no sandbox, so it writes nothing where a program has worked: what that left
    there may be a link to a file of the person's, or a pipe that nobody reads."""
    rules, model = RULES.read_text(encoding="utf-8"), agents.model_to_ask(adapter, launcher.TRIAGE)
    if model is not None:
        return calls.ask(k, a, program, launcher.TRIAGE, model,
                         [{"role": "system", "content": rules}, {"role": "user", "content": text}], ASK_SECONDS)
    inst = calls.new_instance(k, a, launcher.TRIAGE, supply.program(program).family, ws)
    inst.write_zone.mkdir(parents=True)
    (inst.write_zone / MATTER).write_text(f"{rules}\n{text}\n", encoding="utf-8")  # most programs take their prompt on the command line
    until = time.monotonic() + PROGRAM_SECONDS
    return calls.call(k, a, adapter, inst, PROMPT, cfg.limits.per_attempt_usd, cfg, lambda: until - time.monotonic())


def _no_answer(program: str, ending: str, result: agents.CallOutcome) -> str:
    known = supply.program(program)
    if ending == "stopped":
        return "It was stopped."
    if ending in ("timeout", "time_limit"):
        return f"{known.plain} gave no answer in time. Try it again."
    said = [f"{known.plain} gave no answer: {keeper.clean(result.output, 300) or 'it ended without a word'}".rstrip(".") + ".", result.fix]
    if isinstance(result.stop, agents.Quota):
        said.append(_again(result.stop.until))
    if isinstance(result.stop, agents.Login) and known.login:
        said.append(f"`sia {known.login}` signs it in again.")
    return " ".join(filter(None, said))


def command(k, project: str | None, as_json: bool) -> tuple[int, str]:
    """`sia order write [--project NAME] --json`: the talk comes on standard input, and its next entry is the answer."""
    if not as_json:
        return EXIT_REFUSED, "`sia order write` is for SIA's page and needs --json. In a terminal, `sia order add` files an Order."
    try:
        data = sys.stdin.buffer.read(INPUT_BYTES + 1)
        k.catch_stop_signals()
        k.stop_requested = lambda: bool(k.signalled)  # `sia pause` and `sia stop` are about Runs, and a person asked for this one
        k.runs = SimpleNamespace(save=lambda a: None)  # it is no Run, so none is recorded
        if project is not None and project not in projects.registered(k):
            raise Refused(desks.wrong_projects(k) or f"No project is named {brief(project, 40)}. `sia project list` shows them all.")
        code, said = write(k, project, *read_input(data))
    except (ConfigError, Refused) as e:
        code, said = EXIT_REFUSED, {"why": refusal_reason(e)}
    except Exception as e:  # noqa: BLE001 -- whatever is damaged in the home, the page reads one JSON object
        code, said = EXIT_FAILED, {"why": f"SIA could not write this, because something in it is broken ({type(e).__name__}: {brief(e)})."}
    return code, json.dumps(said)  # in ASCII: no encoding of the output can fail on it
