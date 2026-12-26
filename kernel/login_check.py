"""Each program's login: what is on record about it, and the look at it (protected Kernel; locked Order #22).

- A call that fails on login or credentials (the call result's stop is agents.Login) puts its program on record as one whose
  login does not work. Its Run stops (it can resume; the approval stays), and a dispatch gate holds new work for that
  program (kernel/gates.py). The other programs work on. The record stays until a real call goes through.
- A look says whether a program can log in. Claude Code makes one tiny call in the sandbox, logged in the same way as an
  instance (cheapest model, one-character answer); Codex checks SIA's own login with `codex login status`. That is done
  before new work, and after a pass not again for CHECK_EVERY_SECONDS. The login of a program that works through the
  Kernel's model gateway is a key, and only its model service can say whether it still takes it. So nothing is asked before
  a call was refused; then the model of the role whose call that was is asked for one word (model_login.key_works, which
  look is given).
- A program on record is looked at every RECHECK_SECONDS, at once when SIA starts or its key was written, and by each Run
  before that calls it. A look that asks a model is a real call, so its answer takes the record off. One that only finds
  somebody signed in opens the gate and leaves the record: the next call decides. So it is with every look at a program whose
  call was refused again after such an answer. Each of these tries that is refused doubles the rest before the next look.
- `sia mcode-login`, which the user runs once in a terminal: it runs the CLI's own login on SIA's data directory.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import time
from decimal import Decimal
from pathlib import Path

from kernel import agents, claude_login, filelock, launcher, plan_usage, supply
from kernel.limits import ConfigError
from kernel.records import brief

CHECK_EVERY_SECONDS = 3600
RECHECK_SECONDS = 300
MOST_RESTS = 12  # of these between two looks: an hour
CHECK_TIMEOUT_SECONDS = 120
KEY_SECONDS = 90  # as long as a look at a key waits for its model service: a model of one's own may have to load first
LIVE = ("claude-code", "codex")  # the check makes a call or asks the program itself
REAL = (*LIVE, "mcode")          # ... and the programs whose stored login is checked without one


def _file(k) -> Path:
    return k.kernel_dir / "state" / "login.json"


def _load(k) -> dict:
    """What login.json holds. An older Kernel knows only "broken", with "at", "attempt" and "output" in a note.
    - "broken": {program: note}, the logins on record as not working. In a note:
      "at", "output": when that was found last, and the words for it (mark_broken, look);
      "attempt": the Run or round whose call was refused. Without one only a look found it, and a look can end it (mark_broken);
      "role": whose call that was (mark_broken);
      "tries": how many calls were refused after a look had let the work try it (mark_broken);
      "tried": when a look let the work try it, until a call is refused again. Its gate is open (look);
      "since": "at" and "output" of a later look that could not tell (look).
    - "looked": {program: {"at", "files"}}, the last look, and what the person can change as it was then (look, mark_broken).
    - "answered": {program: when}: after a call was refused, a model answered a look, and no call has gone through since (look)."""
    try:
        st = json.loads(_file(k).read_text())
    except (OSError, ValueError):
        return {}
    return st if isinstance(st, dict) else {}


def _update(k, fn):
    with filelock.rewriting(_file(k), lambda: _load(k)) as st:
        return fn(st)


def broken(k) -> dict:
    """{program: note}: the programs whose login is on record as not working."""
    return _load(k).get("broken") or {}


def held(k) -> dict:
    """Those of them that get no work. The work may try the others."""
    return {name: note for name, note in broken(k).items() if "tried" not in note}


def unproved(k) -> dict:
    """{program: when}: the programs whose model answered a look after a call was refused, with no call gone through since. The
    person hears that it works again with that call: a refusal in between would leave them with a word that is not true."""
    return _load(k).get("answered") or {}


def mark_broken(k, program: str, a: dict, output: str, role: str = "implementer") -> None:
    """A call was refused. Calls that were under way together count as one try."""
    now = time.time()

    def fn(st):
        on_record = st.setdefault("broken", {})
        was = on_record.get(program, {})
        on_record[program] = {"at": now, "attempt": a["id"], "output": output[:300], "role": role,
                              "tries": was.get("tries", 0) + ("tried" in was)}
        if not _asks(st, program):  # a look at once would only let the next call be refused too
            last = st.setdefault("looked", {}).setdefault(program, {})
            last.update(at=now, **({"files": _codex_file(k)} if program == "codex" else {}))  # its own call may have written there
    _update(k, fn)
    k.record.event("login_broken", a["id"], program=program, output=output[:300])


def went_through(k, program: str, ending: str, result: agents.CallOutcome, seconds: float) -> None:
    """A call of this program ended, that long after it began. If it began after the login was refused last, was not refused itself
    and its model answered, the login works. A program that broke off before the model said anything proves nothing."""
    st = _load(k)
    since = (st.get("broken", {}).get(program) or {}).get("at") or st.get("answered", {}).get(program)
    answered = ending == "ok" or any((result.tokens or {}).values())
    if since and answered and _ago(since) > seconds and not isinstance(result.stop, agents.Login):
        forget(k, [program])


def _ago(at: float) -> float:
    """The seconds since then. A time still to come was written before the clock was set back, so it is long past."""
    ago = time.time() - at
    return ago if ago >= 0 else float("inf")


def forget(k, programs) -> None:
    """These programs can log in again, or no seat names them any more."""
    def fn(st):
        for name in programs:
            for part in ("broken", "looked", "answered"):
                st.get(part, {}).pop(name, None)
    _update(k, fn)


def _asks(st: dict, program: str) -> bool:
    """Whether a look at this login can say that it works: it asks a model, and no call was refused after such an answer."""
    return (program in agents.GATEWAY_SETTINGS or program == "claude-code") and program not in st.get("answered", {})


def said(k, program: str) -> str:
    """What is on record about a login that does not work: what was said last, and when."""
    def quoted(note: dict) -> str:
        words = brief(note.get("output", ""), 300).replace('"', "'").rstrip(".")
        return f'"{words}" ({plan_usage.when(note.get("at")).strip()})'
    note = broken(k).get(program, {})
    since, tried = note.get("since"), note.get("tried")
    return quoted(note) + (f". SIA looked again, and that could not tell: {quoted(since)}" if since else "") + (
        f". SIA looked again ({plan_usage.when(tried).strip()}) and lets the next work try it" if tried else "")


def what_to_do(k, program: str) -> str:
    if (fix := agents.relay_login(k, program, "fix")) is not None:
        return fix
    if program in ("codex", "fake-codex"):
        return ("Run this command once in a terminal to log in to SIA's own Codex again:\n"
                f"  {agents.codex_login_command(k.login_dir('codex'))}\n")
    if program in ("opencode", "fake-opencode"):
        return "Check the gateway and key file under opencode in the Kernel config (SIA never touches the key itself).\n"
    if program in ("mcode", "fake-mcode"):
        return (f"Run `{_sia(k)} mcode-login` once in a terminal: it opens a browser to sign in to SIA's "
                "own MiniMax Code data directory.\n")
    if not claude_login.has_token(k.kernel_dir):
        return (f"Run `{_sia(k)} claude-login` once in a terminal: log in once with your Claude subscription account. "
                "The long-lived token goes straight into the Kernel, and SIA stops depending on the keychain login "
                "that expires.\n")
    return (f"SIA's own long-lived Claude login may have expired or been revoked: run `{_sia(k)} claude-login` once "
            "more in a terminal.\n")


def keychain_fix(k) -> str:
    """What stops instances reading the keychain (and with it the owner's GitHub login): SIA's own Claude login."""
    return what_to_do(k, "claude-code")


def _sia(k) -> str:
    return f"sia --home {shlex.quote(str(k.home))}"


# ---------------------------------------------------------------- check

class Untold(Exception):
    """The check came to no result: it ran into its time limit, or its model service was not there or has no room. That says
    nothing about the login. fix: what a person does about it, when it stays so."""

    def __init__(self, why: str, fix: str = "Look at this machine's network, then run this again.") -> None:
        super().__init__(why)
        self.fix = fix


def check(k, program: str, root: Path | None = None) -> str:
    """One real program's live login check, as before dispatch: "" when it passes, else what is wrong; Untold when nobody can
    tell. A program that is not installed says so, not that its login failed. root: where the Claude Code check makes its instance (another
    one than a serving Kernel's, for `sia doctor`)."""
    if program == "mcode":  # its programs and data directory are named in the Kernel config, not found on the PATH
        return _check_mcode(k)
    if missing := agents.not_installed(program):
        return f"{missing.why}. {missing.fix}"
    if program == "codex":
        return _check_codex(k)
    root = root or k.home / "run" / "login-check"
    with filelock.hold(root.with_name(f"{root.name}.lock")):  # the dispatcher and a Run may look at the same time
        return _check_claude(k, root)


def _check_claude(k, root: Path) -> str:
    """One tiny call in the sandbox, logged in the same way as an instance. Returns an empty string when it passes."""
    shutil.rmtree(root, ignore_errors=True)
    (root / "ws" / "impl").mkdir(parents=True)
    (root / "ws" / "review").mkdir()
    inst = launcher.Instance("implementer", Path(os.path.realpath(root / "ws")),
                             Path(os.path.realpath(root / "state")), keychain=k.keychain)
    argv = [str(launcher.claude_binary()), "-p", "Reply with one word: ok", "--output-format", "json",
            "--model", "haiku", "--max-budget-usd", "0.05", "--tools", ""]
    # its stored login handed over as for every Claude Code start; on Linux its way out of the sandbox too (ADR-0039)
    launch = agents.through_egress(inst, agents.claude_launch(inst, argv, None))
    launcher.prepare_state(inst, (k.kernel_dir,), launch)
    env = launcher.build_env(inst, launch)
    fds = ()
    try:
        with launcher.serving_egress(inst, launch):
            handed, fds = launcher.handed_over(inst, launch, k.kernel_dir)
            env.update(handed)
            p = subprocess.run(launcher.sandboxed_argv(inst, list(launch.argv), (k.kernel_dir,), launch=launch),
                               env=env, pass_fds=fds, cwd=str(inst.write_zone), capture_output=True, text=True,
                               timeout=CHECK_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Untold(f"Claude Code's login check had no result in {CHECK_TIMEOUT_SECONDS} seconds (the network or proxy may be down).") from None
    finally:
        for fd in fds:
            os.close(fd)
        shutil.rmtree(root, ignore_errors=True)
    out = agents.claude_outcome(p.stdout, p.returncode)
    if out.ok:
        return ""
    if isinstance(out.stop, agents.Quota):
        raise Untold(f"the plan of Claude Code is used up (it said: {out.error.strip()[:200]}).", "Wait until it is back. SIA does so by itself.")
    if isinstance(out.stop, agents.Unavailable):
        raise Untold(f"Claude Code could not ask its model (it said: {out.error.strip()[:200]}).")
    return f"Claude Code cannot log in (it said: {(out.output or p.stderr).strip()[:200]})."


def _check_codex(k) -> str:
    login = k.login_dir("codex")
    if not agents.codex_logged_in(login):
        return "SIA's own Codex login is not done yet."
    env = {"PATH": "/usr/bin:/bin", "HOME": str(login), "CODEX_HOME": str(login)}
    try:
        p = subprocess.run([str(agents.codex_binary()), "login", "status"], env=env, capture_output=True,
                           text=True, timeout=CHECK_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Untold(f"Codex's login check had no result ({e}).") from None
    if p.returncode == 0:
        return ""
    return f"Codex cannot log in (it said: {(p.stdout + p.stderr).strip()[:200]})."


def _check_mcode(k) -> str:
    """SIA's own MiniMax Code login is in the data directory the Kernel config names, and the programs are there. No
    call: the first real call tells whether the login still works (its exit code 3 is read as a broken login)."""
    try:
        settings = agents.mcode_settings(k.config.raw().get("mcode"))
    except ConfigError as e:
        return str(e)
    return agents.mcode_problem(settings, k.home)


def before_sign_in(k) -> tuple[str, str]:
    """The command for the login this home's agents need while none is stored, `sia claude-login`, and what a person should
    know before it: why, what happens on this machine and what it costs. Both "" when there is nothing to do. ConfigError
    when the home's config is wrong, so nobody can tell."""
    team = agents.from_config(k.config.checked().agent)
    if claude_login.has_token(k.kernel_dir) or not supply.needs_keychain(team.programs):
        return "", ""
    return supply.program("claude-code").login, f"""\
Claude Code needs a login of SIA's own to work here. Without it, on macOS, it would read your keychain, which also
holds your GitHub login, so SIA starts no work on a project until it is stored.
It does the sign-in, here in this terminal. It shows a web address, and you sign in there with your Claude
subscription account. SIA never sees your password and asks for no key.
Claude Code then makes a token. SIA keeps it in {claude_login.token_file(k.kernel_dir).parent},
which only you can read, and never shows it. Your own Claude Code login stays as it is.
Signing in uses none of your plan. Runs do."""


def sign_in(k, command: str) -> tuple[int, str]:
    """`sia claude-login` (kernel/claude_login.py) or `sia mcode-login`: the user runs it once in a terminal. It goes
    out on the network the Kernel config names; a config that names none is refused before anything runs."""
    if unread := k.config.read_machine(required=True):
        return 2, unread
    code, said = (_mcode_sign_in(k) if command == supply.program("mcode").login else
                  claude_login.run(k.kernel_dir, launcher.find("claude-code"), launcher.outside_env()))
    if code == 0:
        forget(k, [supply.LOGINS[command]])
    return code, said


def _mcode_sign_in(k) -> tuple[int, str]:
    """`sia mcode-login`: it makes SIA's own MiniMax Code data directory (the one the Kernel config's mcode section
    names) and runs the CLI's own login there, in the user's terminal: the address and the code it prints are shown as
    usual and the browser does the rest. It reads and writes nothing else."""
    try:
        settings = agents.mcode_settings(k.config.raw().get("mcode"))
    except ConfigError as e:
        return 2, str(e)
    if not settings.node.is_file() or not settings.cli.is_file():
        return 2, f"Cannot find the MiniMax Code programs ({settings.node}, {settings.cli}); fix mcode in the Kernel config."
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(settings.data_dir, 0o700)
    config = settings.data_dir / "config.yaml"  # native deletes: see agents.mcode_native_delete
    if not config.exists():
        config.write_text("permission:\n  nativeDelete: true\n")
    try:
        code = subprocess.call([str(settings.node), str(settings.cli), "login"],
                               env={**launcher.outside_env(), "MINIMAX_DATA_DIR": str(settings.data_dir)})
    except OSError as e:
        return 2, f"Could not start MiniMax Code's login ({e})."
    if code != 0:
        return code, "MiniMax Code's login did not finish; nothing was changed. You can run it again."
    return 0, f"Signed in. For SIA, MiniMax Code uses the login in {settings.data_dir}."


# ---------------------------------------------------------------- look

def due(k, team) -> list[str]:
    """The programs of team whose login is looked at now."""
    if gone := (broken(k).keys() | unproved(k).keys()) - team.programs:
        forget(k, gone)  # no seat names them, so nothing would ever look at them again
    st = _load(k)
    return [name for name, adapter in sorted(team.adapters.items()) if _is_due(k, st, adapter)]


def _is_due(k, st: dict, adapter: agents.Adapter) -> bool:
    name = adapter.name
    note, last = st.get("broken", {}).get(name), st.get("looked", {}).get(name, {})
    since = _ago(last.get("at", 0))
    if note is None:
        return name not in agents.GATEWAY_SETTINGS and since >= CHECK_EVERY_SECONDS
    return _changed(last, _files(k, adapter)) or "tried" not in note and since >= RECHECK_SECONDS * min(2 ** note.get("tries", 0), MOST_RESTS)


def look_again(k) -> None:
    """A person may have repaired what is on record: it is due now, however short ago the last look was."""
    _update(k, lambda st: [last.update(at=0) for name, last in st.get("looked", {}).items() if name in st.get("broken", {})])


def _files(k, adapter) -> str:
    """What changes when a person writes the key, the Kernel config, which names it, or the login of a program whose own command
    signs in. "" for the others: a command of SIA signs those in (sign_in)."""
    if adapter.name in agents.GATEWAY_SETTINGS:
        return f"{filelock.stamp(k.config.real)} {filelock.stamp(Path(adapter.settings.key_file))}"
    return _codex_file(k) if adapter.name == "codex" else ""


def _codex_file(k) -> str:
    return str(filelock.stamp(agents.login_dir(k, "codex") / launcher.SECRETS[agents.CODEX_LOGIN].login))


def _changed(last: dict, files: str) -> bool:
    return last.get("files", files) != files


def looks_at(program: str) -> str:
    """What a person reads before a command that they typed waits for a look."""
    seconds = KEY_SECONDS if program in agents.GATEWAY_SETTINGS else CHECK_TIMEOUT_SECONDS
    return f"SIA first looks whether the login of {supply.program(program).plain} works. This can take up to {seconds} seconds."


def look(k, adapter: agents.Adapter, key_works, say=None) -> bool:
    """Look whether a program can log in now, write down what was found, and say it: whether work may start. key_works(k, adapter):
    model_login.key_works, which this file cannot import. say: takes the line for a person who waits (looks_at)."""
    name, at, files = adapter.name, time.time(), _files(k, adapter)
    st = _load(k)
    if (note := st.get("broken", {}).get(name)) and not _asks(st, name) and not _is_due(k, st, adapter):
        return "tried" in note  # it could say no more than the last look did

    def begin(st) -> bool:
        """Written first: a look that dies is not repeated at once. Returns whether the person changed something: then what was
        found before counts no more."""
        looked = st.setdefault("looked", {})
        anew = _changed(looked.get(name, {}), files)
        looked[name] = {"at": at, "files": files}
        if anew:
            st.get("answered", {}).pop(name, None)
            for part in ("tried", "tries"):
                st.get("broken", {}).get(name, {}).pop(part, None)
        return anew
    anew = _update(k, begin)
    if say and (name in agents.GATEWAY_SETTINGS or name in REAL):
        say(looks_at(name))
    settled = True  # whether the login itself is what fails, not something in the way of it
    if name in agents.GATEWAY_SETTINGS:
        why, settled = key_works(k, adapter)
    elif name in REAL:
        try:
            why = check(k, name)
        except Untold as e:
            why, settled = str(e), False
    else:  # fake program: tests use behaviors.login_check in the Kernel config to fake a broken login
        why = "fake login failed" if (getattr(adapter, "behaviors", {}) or {}).get("login_check") == "fail" else ""
    if k.stop_requested():  # it may have cut the look short: what that found says nothing about the login
        return False
    found = {"at": at, "output": why[:300]}

    def end(st) -> None:
        on_record = st.setdefault("broken", {})
        was = on_record.get(name, {})
        refused = was.get("attempt")
        if why and settled:
            on_record[name] = {**{x: was[x] for x in ("attempt", "role", "tries") if x in was}, **found}
        elif why and was:
            was["since"] = found
        elif refused and not anew and not _asks(st, name):
            was["tried"] = at
            was.pop("since", None)
        elif not why:
            on_record.pop(name, None)
            if refused and not anew:
                st.setdefault("answered", {})[name] = at
    _update(k, end)
    k.record.event("login_check_failed", None, problems={name: why}) if why else k.record.event("login_check_passed", None, programs=[name])
    return not why
