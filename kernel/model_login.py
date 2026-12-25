"""The model an agent program works with through the Kernel's gateway (protected Kernel): asked for, tried and stored.

Such a program has no login of its own. It needs a model service's address, the name of a model there and a key, and only
the gateway holds the key (kernel/agents.py: Gateway). `sia cursor-login` asks for the three and for the two token limits,
puts one tiny question to the model through the gateway, and writes the program's section of the Kernel config only after
an answer: stopped anywhere, the home is as it was. The key is typed unseen or copied from a file the person names. It goes
into kernel/credentials/, which only this user can read, and into no text, record or command line.

`sia start` uses the same code (sign_in), and `sia doctor` has the program itself answer one word (check).
"""

from __future__ import annotations

import dataclasses
import os
import re
import shutil
import signal
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from kernel import agents, calls, filelock, launcher, limits, login_check, questions, runs, sandbox_run, supply
from kernel import survivors
from kernel.questions import ask, say
from kernel.records import brief

ONE_WORD = "Reply with one word: ok"
TRY_SECONDS = 90
UNBOUND = {cap: 10 ** 12 for cap in agents.CAPS}  # the one tiny question is asked whatever the limits are
SHARED = 6  # characters in a row of the key that a service's answer may not repeat on this terminal
FILLED = {"base_url": "https://localhost", "key_file": "/key", "model": "m", "limits": {cap: 1 for cap in agents.CAPS}}
WRONG = {"base_url": "Write the whole address, starting with https://, without a key or a question mark in it.",
         "model": "Write the name as the service lists it: one line, with no spaces or quotes."}
DEEPEST = Path("run", "a-00000", "001-implementer", agents.GATEWAY_SOCKET)  # a call's way to the gateway, in the home


def no_room(home: Path, program: str) -> str:
    """Why this program could not work in a home there: its way to the gateway is a socket, whose path may only be so long.
    "" when it can."""
    most = agents.SOCKET_PATH_MAX - len(str(DEEPEST)) - 1
    if program not in agents.GATEWAY_SETTINGS or len(os.fsencode(home)) <= most:
        return ""
    return (f"The path {home} is too long: {supply.program(program).plain} needs a home whose whole path has at most {most} "
            "bytes. Name a folder higher up.")


def missing(k) -> str:
    """The program among this home's seats that has no model yet: the Kernel config has no section for it. "" when none
    is missing, and for a config that is wrong in another way."""
    try:
        agents.from_config(limits.agent_of(k.config.raw()))
    except agents.NoModel as e:
        return e.program
    except limits.ConfigError:
        pass
    return ""


def sign_in(k, command: str) -> tuple[int, str]:
    """The commands that store a login (supply.LOGINS): what a program without one needs is asked here; the others sign
    in through the program itself (login_check.sign_in)."""
    program = supply.LOGINS[command]
    if program not in agents.GATEWAY_SETTINGS:
        return login_check.sign_in(k, command)
    if unread := k.config.read_machine(required=True):
        return runs.EXIT_REFUSED, unread
    try:
        return runs.EXIT_OK, _set_up(k, program)
    except KeyboardInterrupt:
        return runs.EXIT_PAUSED, "Stopped. Nothing was stored."
    except questions.Stopped as e:
        return e.code, "\n".join([*e.lines, "Nothing was stored."])


def _set_up(k, program: str) -> str:
    p, had = supply.program(program), k.config.raw().get(supply.program(program).settings)
    had = had if isinstance(had, dict) else {}
    folder = k.kernel_dir / "credentials"
    stored, new = folder / f"{program}-key", folder / f"{program}-key.new"
    say(f"  {p.plain} does the work with a model that you choose. You need no {p.plain} account. You need a model service that",
        "  takes OpenAI's \"chat completions\" requests, and three things from it: its address, the name of a model, a key.",
        "  SIA keeps the key in a file that only you can read, and never shows it. The agents never get it: the Kernel",
        "  puts it into each request, outside their sandbox.")
    caps = had.get("limits") or _limits(k, p)
    address, model, key = had.get("base_url", ""), had.get("model", ""), _read(had.get("key_file"))
    say("")
    try:
        while True:
            address = ask(f"  The service's address{_keeps(address) or ', such as https://api.example.com/v1'}: ",
                          _field(program, "base_url"), address)
            model = ask(f"  The model's name{_keeps(model)}: ", _field(program, "model"), model)
            key = ask("  The key, or the path of a file that holds it; nothing shows as you type"
                      f"{' (Enter keeps the one you gave)' if key else ''}: ", _key(key), read=questions.unseen)
            filelock.save_secret(new, key.encode())
            section = {**had, "base_url": address, "key_file": str(new), "model": model, "limits": caps}
            say("", "  SIA now asks the model for one word, to see that it answers. This uses a little of your plan there.")
            if not (why := _refusal(k, program, {**section, "limits": UNBOUND}, key)):
                break
            say(f"  FAIL  {why}", "", "  Answer the three again. Enter keeps what you gave, and n stops.")
        say("  ok    it answered")
        os.replace(new, stored)
    finally:
        new.unlink(missing_ok=True)
    with k.config.rewrite() as raw:
        raw[p.settings] = {**section, "key_file": str(stored)}
    return (f"  Stored: the agents work with {model} from now on. `sia {p.login}` changes the model, the address or the key.\n"
            f"  The limits are under {p.settings} in {k.config.real}.")


def _limits(k, p: supply.Program) -> dict:
    say("", "  First, two limits on what the agents may use. SIA counts them in tokens, as model services do. Each request",
        "  sends the whole conversation again, so one Run can use millions. You can change both later.")
    a_run = ask("  Millions of tokens a Run may use before SIA stops it, such as 20: ", _millions)
    a_day = ask("  Millions of tokens a day before SIA waits for tomorrow, such as 100: ", _millions)
    return {"per_call": a_run, "per_run": a_run, "per_day": a_day}


def _millions(answer: str) -> int:
    return max(1, int(questions.positive(answer) * 1_000_000))


def _keeps(value: str) -> str:
    return f" (Enter keeps {value})" if value else ""


def _field(program: str, name: str):
    """The answer, when the program's own reader of the Kernel config takes it for this field."""
    def parse(answer: str) -> str:
        if name == "base_url":  # as a service's own page often shows it
            answer = answer.rstrip("/").removesuffix("/chat/completions")
        try:
            agents.GATEWAY_SETTINGS[program]({**FILLED, name: answer})
        except limits.ConfigError:
            raise ValueError(WRONG[name]) from None
        return answer
    return parse


def _key(kept: str):
    """The key as typed, or out of the file whose path was typed. What is wrong with an answer is said without it."""
    def parse(answer: str) -> str:
        if not answer and kept:
            return kept
        file = questions.path(answer)
        if answer.startswith(("/", "~", "./", "../", "'", '"')) or os.path.isfile(file):
            try:
                with open(file, "rb") as f:
                    answer = f.read(8192).decode("ascii", "replace").strip()
            except OSError as e:
                raise ValueError(f"That file cannot be read ({e.strerror}).") from None
            if not agents.KEY.fullmatch(answer.encode("ascii", "replace")):
                raise ValueError("That file does not hold a key alone, on one line.")
        elif not agents.KEY.fullmatch(answer.encode("ascii", "replace")):
            raise ValueError("That is no key: a key is one word of 8 or more letters, digits and signs.")
        return answer
    return parse


def _read(file) -> str:
    try:
        return agents.read_key(Path(file)) if isinstance(file, str) else ""
    except limits.ConfigError:
        return ""


# ---------------------------------------------------------------- one word

def _refusal(k, program: str, section: dict, key: str) -> str:
    """Put one tiny question to the model with these settings, through the gateway (calls.ask): "" when it answers, else
    what is wrong, in plain words."""
    asking = _no_run(k, SimpleNamespace(raw=lambda: {supply.program(program).settings: section}))
    if why := agents.relay_login(asking, program, "problem"):
        raise questions.Stopped(runs.EXIT_REFUSED, f"{why}.")  # where this home is, not what was answered
    with tempfile.TemporaryDirectory(prefix="sia-model-") as log:
        ending, out = calls.ask(asking, {"id": _name(), "log_dir": log}, program, "implementer", section["model"],
                                [{"role": "user", "content": ONE_WORD}], TRY_SECONDS)
    return "" if ending == "ok" else _plainly(out, key)


# Why no connection was made, by the name of the error the gateway gives.
NO_CONNECTION = {"gaierror": "no such host name was found", "ConnectionRefusedError": "nothing answers there",
                 "SSLCertVerificationError": "its certificate is not valid, so nobody can tell whose it is",
                 "SSLError": "it does not speak https"}


def _plainly(out: agents.CallOutcome, key: str) -> str:
    said = brief(out.error)
    if lost := re.fullmatch(r"Cannot reach the model gateway \((\w+)\)", said):
        return (f"The address cannot be reached: {NO_CONNECTION.get(lost[1], lost[1])}. SIA connects to it directly, not "
                "through a proxy.")
    found = re.search(r"\bHTTP (\d{3})\b", out.output)
    status = int(found[1]) if found else 0
    if status in (401, 403):  # what the service says of a key can hold a part of it
        return f"The service refused the key (HTTP {status}). Is it whole, still valid, and a key for this address?"
    if status in (200, 404, 405):
        why = (f"Something answers there, but not that model (HTTP {status}). The address usually ends in /v1, and the name "
               "has to be one that the service lists")
    elif status in (402, 429):
        why = f"The service takes no request now (HTTP {status}). The plan or credit there may be used up"
    elif status >= 500:
        why = f"The service had a fault of its own (HTTP {status}). Try again in a while"
    elif status:
        why = f"The service turned the request down (HTTP {status})"
    else:
        why = f"The model gave no answer that SIA can use: {out.output}"
    shows_key = any(key[i:i + SHARED] in said for i in range(len(key) - SHARED + 1))
    return f"{why}." + (f" It said: {said}" if said and not shows_key else "")


class _OneWord:
    """The program's own start with one thing to ask, without the note that sends an agent to its guide first."""

    def __init__(self, adapter: agents.Adapter) -> None:
        self.adapter = adapter
        self.name, self.settings, self.outcome = adapter.name, adapter.settings, adapter.outcome

    def launch(self, inst: launcher.Instance, prompt: str, budget: Decimal, resume: str | None = None) -> launcher.Launch:
        start = self.adapter.launch(inst, prompt, budget, resume)
        return dataclasses.replace(start, stdin=prompt) if start.stdin else start


def check(k, program: str) -> str:
    """The program itself answers one word in the sandbox, with this home's settings: "" when it does, else what is
    wrong. It works in a folder of its own under run/, as long as a Run's (a socket's path may only be so long), and
    leaves nothing there. Its tokens count for the day."""
    site = k.home / "run" / "doctor"
    shutil.rmtree(site, ignore_errors=True)
    inst = launcher.Instance("implementer", site / "ws", site / "001-implementer", program, k.login_dir(program),
                             k.keychain, k.sandbox_read)
    a = {"id": _name(), "log_dir": str(site / "log")}
    try:
        inst.write_zone.mkdir(parents=True)
        (inst.attempt_dir / "review").mkdir()
        inst.state_dir.mkdir()
        adapter = _OneWord(agents.from_config(k.config.checked().agent).adapters[program])
        ending, out = calls.call(_no_run(k, k.config), a, adapter, inst, ONE_WORD, Decimal("1"),
                                 SimpleNamespace(call_timeout_seconds=TRY_SECONDS), lambda: float("inf"))
    except limits.ConfigError as e:
        return limits.refusal_reason(e)
    finally:
        sandbox_run.kill_group(a.get("agent_pgid"), signal.SIGKILL)  # Ctrl-C came while it ran
        survivors.clear(inst.attempt_dir)
        shutil.rmtree(site, ignore_errors=True)
    if ending == "ok":
        return ""
    return f"it gave no answer in {TRY_SECONDS} seconds" if ending == "timeout" else f"{out.output} {out.fix}".strip()


def _name() -> str:
    return f"check-{int(time.time() * 1000)}"  # what the token record books it on: no Run, and never twice the same


def _no_run(k, config) -> SimpleNamespace:
    """The Kernel as a call sees it, for no Run: no record, no stop switch."""
    return SimpleNamespace(home=k.home, kernel_dir=k.kernel_dir, config=config, stop_requested=lambda: False,
                           record=SimpleNamespace(event=lambda *a, **kw: None), runs=SimpleNamespace(save=lambda a: None),
                           clear=lambda a, ws: survivors.clear(ws))
