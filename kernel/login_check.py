"""Login check, and "stop dispatching new work while a login is broken" (protected Kernel; locked Order #22).

- Before a new Run is dispatched, check that every agent program it needs can log in: Claude Code makes one tiny call
  in the sandbox, logged in the same way as an instance (cheapest model, one-character answer); Codex checks SIA's
  own login with `codex login status`. After a pass, no check for CHECK_EVERY_SECONDS. The login of a program that works
  through the Kernel's model gateway is a key, and only its model service can say whether it still takes it. So nothing is
  asked before a call was refused; then the model is asked for one word (model_login.still_refused, which gate is given).
- When a call fails on login or credentials (the call result's stop is agents.Login), that Run ends as stopped (it can
  resume; the approval stays). The Kernel records "login broken", stops dispatching new work and tells the decision
  maker what to do. It then checks again every RECHECK_SECONDS; once a check passes it dispatches again and resumes
  the Runs that stopped on login.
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

from kernel import agents, claude_login, filelock, launcher, supply
from kernel.limits import ConfigError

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
    """{program: note}: the programs whose login is recorded as broken."""
    return _load(k).get("broken") or {}


def mark_broken(k, program: str, a: dict, output: str) -> None:
    def fn(st):
        st.setdefault("broken", {})[program] = {"at": time.time(), "attempt": a["id"], "output": output[:300]}
        st.pop("ok_at", None)
    _update(k, fn)
    k.record.event("login_broken", a["id"], program=program, output=output[:300])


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
    return _check_claude(k, root) if program == "claude-code" else _check_codex(k)


def _check_claude(k, root: Path | None = None) -> str:
    """One tiny call in the sandbox, logged in the same way as an instance. Returns an empty string when it passes."""
    root = root or k.home / "run" / "login-check"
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
        look_again(k)
    return code, said


def look_again(k) -> None:
    """A person may have repaired a login since the last check: the next one looks for itself, however short ago that was."""
    _update(k, lambda st: st.pop("tried_at", None))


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


def _check(k, team, recorded: dict, still_refused) -> dict[str, str]:
    """recorded: the programs whose login is on record as broken."""
    problems = {}
    for program in sorted(team.programs):
        if program in REAL:
            why = check(k, program)
        elif program in agents.GATEWAY_SETTINGS:
            why = still_refused(k, program) if program in recorded else ""
        else:  # fake program: tests use behaviors.login_check in the Kernel config to fake a broken login
            adapter = team.adapters[program]
            why = "fake login failed" if (getattr(adapter, "behaviors", {}) or {}).get("login_check") == "fail" else ""
        if why:
            problems[program] = why
    return problems


def gate(k, team, still_refused, force: bool = False) -> tuple[bool, str, bool]:
    """Ask before a new Run is dispatched: may we dispatch? Returns (may dispatch, the plain reason when not, whether
    this just recovered from "login broken"). still_refused(k, program): model_login.still_refused, which this file cannot
    import."""
    st = _load(k)
    now = time.time()
    was_broken = bool(st.get("broken"))
    if not force and not was_broken and now - st.get("ok_at", 0) < CHECK_EVERY_SECONDS:
        return True, "", False
    if was_broken and not force and now - st.get("tried_at", 0) < RECHECK_SECONDS and not new_settings(k):
        return False, _blocked_text(k, st["broken"]), False
    problems = _check(k, team, st.get("broken") or {}, still_refused)
    if problems:
        def fn(s):
            s["tried_at"] = now
            for program, why in problems.items():
                s.setdefault("broken", {}).setdefault(program, {"at": now, "attempt": None, "output": why})
        st = _update(k, fn)
        k.record.event("login_check_failed", None, problems=problems)
        return False, _blocked_text(k, st["broken"]), False

    def ok(s):
        s.update(ok_at=now, broken={}, tried_at=now)
    _update(k, ok)
    k.record.event("login_check_passed", None, programs=sorted(team.programs & set(REAL)) or sorted(team.programs))
    if was_broken:
        k.record.event("login_restored", None)
    return True, "", was_broken


def new_settings(k) -> bool:
    """Whether the Kernel config, which names the key, was written since the last check of a key that was refused."""
    st = _load(k)
    if not any(program in agents.GATEWAY_SETTINGS for program in st.get("broken") or {}):
        return False
    try:
        return k.config.real.stat().st_mtime > st.get("tried_at", 0)
    except OSError:
        return False


def _blocked_text(k, br: dict) -> str:
    lines = ["SIA paused dispatching new work: a program cannot log in. Work in progress finishes as usual; "
             "dispatch resumes on its own once the login is fixed."]
    for program, info in sorted(br.items()):
        lines.append(f"- {supply.program(program).plain}: {str(info.get('output', ''))[:200]}")
        lines.append("  " + what_to_do(k, program).strip())
    return "\n".join(lines)
