"""Each program's login: what is on record about it, and the look at it (protected Kernel; locked Order #22).

- A call that fails on login or credentials (the call result's stop is agents.Login) puts its program on record as one whose
  login does not work. Its Run stops (it can resume; the approval stays), and a dispatch gate holds new work for that
  program until the record goes (kernel/gates.py). The other programs work on.
- A look says whether a program can log in. Claude Code makes one tiny call in the sandbox, logged in the same way as an
  instance (cheapest model, one-character answer); Codex checks SIA's own login with `codex login status`. That is done
  before new work, and after a pass not again for CHECK_EVERY_SECONDS. The login of a program that works through the
  Kernel's model gateway is a key, and only its model service can say whether it still takes it. So nothing is asked before
  a call was refused; then the model is asked for one word (model_login.key_works, which look is given).
- A program on record is looked at every RECHECK_SECONDS, at once when SIA starts or its key was written, and by each Run
  before that calls it. What a look finds is written down: the record says what is true now.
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
CHECK_TIMEOUT_SECONDS = 120
LIVE = ("claude-code", "codex")  # the check makes a call or asks the program itself
REAL = (*LIVE, "mcode")          # ... and the programs whose stored login is checked without one


def _file(k) -> Path:
    return k.kernel_dir / "state" / "login.json"


def _load(k) -> dict:
    try:
        st = json.loads(_file(k).read_text())
    except (OSError, ValueError):
        return {}
    return st if isinstance(st, dict) else {}


def _update(k, fn) -> dict:
    with filelock.rewriting(_file(k), lambda: _load(k)) as st:
        fn(st)
    return st


def broken(k) -> dict:
    """{program: note}: the programs whose login is on record as not working. A note has when that was found ("at") and the
    words for it ("output"); "since" has the same of a later look that could not tell."""
    return _load(k).get("broken") or {}


def mark_broken(k, program: str, a: dict, output: str) -> None:
    note = {"at": time.time(), "attempt": a["id"], "output": output[:300]}
    _update(k, lambda st: st.setdefault("broken", {}).update({program: note}))
    k.record.event("login_broken", a["id"], program=program, output=output[:300])


def forget(k, programs) -> None:
    """These programs can log in again, or no seat names them any more."""
    def fn(st):
        for name in programs:
            for part in ("broken", "looked"):
                st.get(part, {}).pop(name, None)
    _update(k, fn)


def said(k, program: str) -> str:
    """What is on record about a login that does not work: what was said last, and when."""
    def quoted(note: dict) -> str:
        words = brief(note.get("output", ""), 300).replace('"', "'").rstrip(".")
        return f'"{words}" ({plan_usage.when(note.get("at")).strip()})'
    note = broken(k).get(program, {})
    since = note.get("since")
    return quoted(note) + (f". SIA looked again, and that could not tell: {quoted(since)}" if since else "")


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

def check(k, program: str, root: Path | None = None) -> str:
    """One real program's live login check, as before dispatch: "" when it passes, else what is wrong. A program that
    is not installed says so, not that its login failed. root: where the Claude Code check makes its instance (another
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
        return f"Claude Code's login check had no result in {CHECK_TIMEOUT_SECONDS} seconds (the network or proxy may be down)."
    finally:
        for fd in fds:
            os.close(fd)
        shutil.rmtree(root, ignore_errors=True)
    out = agents.parse_claude_json(p.stdout, p.returncode)
    if out.ok:
        return ""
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
        return f"Codex's login check had no result ({e})."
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
    if gone := broken(k).keys() - team.programs:
        forget(k, gone)  # no seat names them, so nothing would ever look at them again
    st, now, out = _load(k), time.time(), []
    for name, adapter in sorted(team.adapters.items()):
        last = st.get("looked", {}).get(name, {})
        since = now - last.get("at", 0)
        if name in st.get("broken", {}):
            if since >= RECHECK_SECONDS or last.get("files") != _files(k, adapter):
                out.append(name)
        elif name not in agents.GATEWAY_SETTINGS and since >= CHECK_EVERY_SECONDS:
            out.append(name)
    return out


def look_again(k) -> None:
    """A person may have repaired what is on record: it is due now, however short ago the last look was."""
    _update(k, lambda st: [st.get("looked", {}).pop(name, None) for name in st.get("broken", {})])


def _files(k, adapter) -> str:
    """What changes when a person writes the key, or the Kernel config, which names it. "" for a login that is no key."""
    if adapter.name not in agents.GATEWAY_SETTINGS:
        return ""
    return f"{filelock.stamp(k.config.real)} {filelock.stamp(Path(adapter.settings.key_file))}"


def look(k, adapter: agents.Adapter, key_works) -> bool:
    """Look whether a program can log in now, write down what was found, and say it. key_works(k, adapter):
    model_login.key_works, which this file cannot import."""
    name, at = adapter.name, time.time()
    seen = {"at": at, "files": _files(k, adapter)}  # written first: a look that dies is not repeated at once
    _update(k, lambda st: st.setdefault("looked", {}).update({name: seen}))
    settled = True  # whether the login itself is what fails, not something in the way of it
    if name in agents.GATEWAY_SETTINGS:
        why, settled = key_works(k, adapter)
    elif name in REAL:
        why = check(k, name)
    else:  # fake program: tests use behaviors.login_check in the Kernel config to fake a broken login
        why = "fake login failed" if (getattr(adapter, "behaviors", {}) or {}).get("login_check") == "fail" else ""
    if k.stop_requested():  # it may have cut the look short: what that found says nothing about the login
        return False
    note = {"at": at, "output": why[:300]}

    def fn(st):
        on_record = st.setdefault("broken", {})
        if not why:
            on_record.pop(name, None)
        elif settled:
            on_record[name] = note
        elif name in on_record:
            on_record[name]["since"] = note
    _update(k, fn)
    k.record.event("login_check_failed", None, problems={name: why}) if why else k.record.event("login_check_passed", None, programs=[name])
    return not why
