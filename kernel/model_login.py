"""The model an agent program works with through the Kernel's gateway (protected Kernel): asked for, tried and stored.

Such a program has no login of its own. It needs a model service's address, the name of a model there and a key, and only
the gateway holds the key (kernel/agents.py: Gateway). `sia cursor-login` asks for the three and for the two token limits
(`sia antigravity-login` for no address: there is one service it can work with), puts one tiny question to the model
through the gateway, and after an answer writes the program's section of the Kernel config. That one write is the switch:
each key has a file of its own, which the section names, so stopped anywhere before it the home works as it did. The key is
typed unseen or copied from a file the person names. It goes into kernel/credentials/, which only this user can read, and
into no text, record or command line.

`sia start` uses the same code (sign_in), and `sia doctor` has the program itself answer one word (check).
"""

from __future__ import annotations

import codecs
import dataclasses
import json
import os
import re
import secrets
import shutil
import signal
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from kernel import agents, calls, filelock, launcher, limits, login_check, questions, runs, sandbox_run, supply
from kernel import survivors
from kernel.config import Unchanged
from kernel.questions import ask, say
from kernel.records import brief

ONE_WORD = "Reply with one word: ok"
TRY_SECONDS = 90
UNBOUND = {cap: 10 ** 12 for cap in agents.CAPS}  # the one tiny question is asked whatever the limits are
MOST_MILLIONS = 10_000  # of tokens in an answer; more is a number of tokens, not of millions
FILLED = {"base_url": "https://localhost", "key_file": "/key", "model": "m", "limits": {cap: 1 for cap in agents.CAPS}}
WRONG = {"base_url": "Write the whole URL, starting with https://, without a key or a question mark in it.",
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
    try:
        if not isinstance(json.loads(k.config.real.read_text()), dict):
            raise ValueError("it is no JSON object")
    except FileNotFoundError:
        return runs.EXIT_REFUSED, f"There is no SIA home at {k.home}. `sia start` makes one."
    except (OSError, ValueError) as e:
        return runs.EXIT_REFUSED, f"The Kernel config {k.config.real} cannot be read ({brief(str(e))}). Correct it first."
    if unread := k.config.read_machine(required=True):
        return runs.EXIT_REFUSED, unread
    new = k.kernel_dir / "credentials" / f"{program}-key-{secrets.token_hex(4)}"
    try:
        return runs.EXIT_OK, _set_up(k, program, new)
    except KeyboardInterrupt:
        code, said = runs.EXIT_PAUSED, "Stopped."
    except questions.Stopped as e:
        code, said = e.code, "\n".join(e.lines)
    except (limits.ConfigError, Unchanged) as e:
        code, said = runs.EXIT_REFUSED, limits.refusal_reason(e)
    except OSError as e:
        code, said = runs.EXIT_REFUSED, f"The settings cannot be written ({e.strerror})."
    section = k.config.raw().get(supply.program(program).settings)
    stored = isinstance(section, dict) and section.get("key_file") == str(new)
    return code, f"{said}\n{'The new settings are stored.' if stored else 'Nothing was stored.'}"


def _set_up(k, program: str, new: Path) -> str:
    """Ask, try and store. new: the file for the key, which no other login writes."""
    p, had = supply.program(program), k.config.raw().get(supply.program(program).settings)
    had = had if isinstance(had, dict) else {}
    kept = {name: had[name] for name in ("base_url", "model", "limits") if name in had and _reads(program, name, had[name])}
    say(*(f"  {line}" for line in p.needs),
        f"  SIA keeps the key in a file that only you can read, and never shows it. {p.plain} never gets it: the Kernel",
        "  puts it into each request, outside the sandbox.", "")
    url, model, key, caps = kept.get("base_url", p.service), kept.get("model", ""), _read(had.get("key_file")), kept.get("limits")
    while True:
        if not p.service:
            url = ask(f"  The service's base URL{_keeps(url) or ', such as https://api.example.com/v1'}: ",
                      _field(program, "base_url"), url)
        model = ask(f"  The model's name{_keeps(model) or (f' (Enter takes {p.model})' if p.model else '')}: ",
                    _field(program, "model"), model or p.model)
        key = ask("  The API key, or the path of a file that holds it; nothing shows as you type"
                  f"{' (Enter keeps the one you gave)' if key else ''}: ", _key(key), read=questions.unseen)
        caps = caps or _limits(k, p)
        say("", "  SIA now asks the model for one word, to see that it answers. This uses a little of your plan there.")
        if not (why := _store(k, program, {**had, "base_url": url, "key_file": str(new), "model": model, "limits": caps}, key)):
            break
        say(f"  FAIL  {why}", "", f"  Answer the {'two' if p.service else 'three'} again. Enter keeps what you gave, and n stops.")
    say("  ok    it answered")
    own = ", ".join(f"{role} ({name})" for role, name in had.get("models", {}).items() if name != model)
    return "\n".join([
        f"  Stored: {p.plain} works with {model} from now on{f', except as: {own}' if own else ''}.",
        *([f"  {p.settings}.models in the Kernel config names those. `sia doctor` tries every model."] if own else []),
        *([] if _seated(k, program) else [f"  But {p.plain} works at no station of this home: agent in the Kernel config says which program does."]),
        f"  `sia {p.login}` changes the model{'' if p.service else ', the URL'} or the key.",
        f"  The limits are under {p.settings} in {k.config.real}."])


def _seated(k, program: str) -> bool:
    try:
        return program in agents.from_config(limits.agent_of(k.config.raw())).programs
    except limits.ConfigError:
        return True  # what is wrong there is not for here to say


def _store(k, program: str, section: dict, key: str) -> str:
    """Try these settings and, once the model answered, make them the home's: "" then, else what is wrong."""
    new, name = Path(section["key_file"]), supply.program(program).settings
    trial = SimpleNamespace(raw=lambda: {name: {**section, "limits": UNBOUND, "models": {}}})
    with filelock.hold(k.kernel_dir / "state" / f"{program}-key.lock"):  # two at once would clear each other's file
        try:
            agents.GATEWAY_SETTINGS[program](section)  # with what a person wrote in it by hand
            filelock.save_secret(new, key.encode())
            if why := agents.relay_login(_no_run(k, trial), program, "problem"):
                raise questions.Stopped(runs.EXIT_REFUSED, f"{why}.")  # where this home is, not what was answered
            if refused := _refusal(k, trial, program, "implementer"):
                return refused.why
            if supply.program(program).own_models and (unknown := _unknown(k, trial, program)):
                return unknown
            with k.config.rewrite() as raw:
                raw[name] = section
            login_check.forget(k, [program])
        finally:
            _clear_keys(k, program, new)
    return ""


def _clear_keys(k, program: str, new: Path) -> None:
    """Remove the files of keys given here that no config names: the one before, or new when it did not get that far."""
    named = set()
    for config in (k.config.real, k.config.last_good):  # a running SIA goes by the second while the first is broken
        try:
            sections = json.loads(config.read_text()).values()
        except FileNotFoundError:
            continue
        except (OSError, ValueError, AttributeError):  # nobody can tell what it names, but not new
            return new.unlink(missing_ok=True)
        named |= {os.path.realpath(s["key_file"]) for s in sections
                  if isinstance(s, dict) and isinstance(s.get("key_file"), str)}
    name = rf"{program}-key-[0-9a-f]{{8}}"  # sign_in's, and save_secret's before it is whole
    given = re.compile(rf"{name}|\.{name}\.[0-9]+\.tmp")
    for file in new.parent.iterdir():  # any other name is a file that a person put here
        if given.fullmatch(file.name) and os.path.realpath(file) not in named:
            file.unlink(missing_ok=True)


def _limits(k, p: supply.Program) -> dict:
    say("", "  Now two limits on what SIA may use. It counts them in tokens, as the service does. Each request sends",
        "  the whole conversation again: a Run for one very small change took 14 requests and 4.4 million tokens, most of",
        "  them read from the service's cache. If you pay for what you use, the limit for a day is what bounds your bill.",
        "  You can change both later.")
    a_run = ask("  Millions of tokens a Run may use before SIA stops it, such as 20: ", _millions(0))
    a_day = ask("  Millions of tokens a day before SIA waits for tomorrow, such as 100: ", _millions(a_run))
    return {"per_call": a_run, "per_run": a_run, "per_day": a_day}


def _millions(least: int):
    """That many million tokens. Too many is a number of tokens; a day with fewer than least, a Run's, would end it."""
    def parse(answer: str) -> int:
        millions = questions.positive(answer)
        if millions > MOST_MILLIONS:
            raise ValueError(f"That is {millions:,} million tokens. Write 20 for 20 million.")
        if millions * 1_000_000 < least:
            raise ValueError(f"One Run may use {least / 1_000_000:g} million, so a day needs at least that.")
        return max(1, int(millions * 1_000_000))
    return parse


def _keeps(value: str) -> str:
    return f" (Enter keeps {value})" if value else ""


def _reads(program: str, name: str, value) -> bool:
    """Whether the program's own reader of the Kernel config takes the value for this field."""
    try:
        agents.GATEWAY_SETTINGS[program]({**FILLED, name: value})
    except limits.ConfigError:
        return False
    return True


def _field(program: str, name: str):
    def parse(answer: str) -> str:
        if name == "base_url":  # as a service's own page often shows it
            answer = answer.rstrip("/").removesuffix("/chat/completions")
        if not _reads(program, name, answer):
            raise ValueError(WRONG[name])
        return answer
    return parse


def _key(kept: str):
    """The key as typed, or out of the file whose path was typed. What is wrong with an answer is said without it."""
    def parse(answer: str) -> str:
        if not answer and kept:
            return kept
        file = questions.path(answer)
        if len(answer) > 1 and answer[0] == answer[-1] and answer[0] in "'\"":  # a path from a terminal, a key from a page
            answer = answer[1:-1]
        if answer.startswith(("/", "~", "./", "../")) or os.path.isfile(file):
            try:
                with open(file, "rb") as f:
                    held = f.read(8192).removeprefix(codecs.BOM_UTF8).strip()  # some editors begin a file with that mark
            except OSError as e:
                raise ValueError(f"That file cannot be read ({e.strerror}).") from None
            if not agents.KEY.fullmatch(held):
                raise ValueError("That file does not hold a key alone, on one line.")
            return held.decode("ascii")
        if not answer.isascii() or not agents.KEY.fullmatch(answer.encode()):
            raise ValueError("That is no key: a key is one word of 8 or more plain letters, digits and signs.")
        return answer
    return parse


def _read(file) -> str:
    try:
        return agents.read_key(Path(file)) if isinstance(file, str) else ""
    except limits.ConfigError:
        return ""


# ---------------------------------------------------------------- one word

WAIT = "SIA needs no change for this. Try again later, or look at your plan at that service."


def _refusal(k, config, program: str, role: str) -> agents.Unready | None:
    """None when the role's model answers with the settings in config, else what is wrong and what a person does about it."""
    return _one_word(k, config, program, role).unready


@dataclasses.dataclass(frozen=True)
class _Heard:
    """What came of the one word."""
    status: int  # the HTTP status of the service, 0 when it gave none
    unready: agents.Unready | None = None  # None when the model answers, else what is wrong and what a person does about it
    key_refused: bool = False


def _one_word(k, config, program: str, role: str, stopped=lambda: False, seconds: float = 0) -> _Heard:
    """Put one tiny question to the role's model with the settings in config, through the gateway (calls.ask), for so many seconds
    at most (0: TRY_SECONDS) and until stopped() says so."""
    section, alone = supply.program(program).settings, supply.program(program).service
    settings = agents.GATEWAY_SETTINGS[program](config.raw().get(section))
    model, where = agents.asked_for(settings, role)
    with tempfile.TemporaryDirectory(prefix="sia-model-") as log:
        ending, out = calls.ask(_no_run(k, config, stopped), {"id": _name(), "log_dir": log}, program, role, model,
                                [{"role": "user", "content": ONE_WORD}], seconds or TRY_SECONDS)
    if ending == "ok":
        return _Heard(200)
    said, login = brief(out.error), login_check.what_to_do(k, program).strip()
    if said in (agents.POINTS_ELSEWHERE, agents.COMPRESSED):
        return _Heard(0, agents.Unready(f"{said}.", login))
    if lost := re.fullmatch(r"Cannot reach the model gateway \((\w+)\)", said):
        return _Heard(0, agents.Unready(f"The {'service' if alone else 'URL'} cannot be reached: "
                                        f"{NO_CONNECTION.get(lost[1], 'the connection failed')}. {_way(k, settings)}", login))
    status, fix = _status(out.output), login
    if status in (401, 403) or isinstance(out.stop, agents.Login):
        why = f"The service refused the key (HTTP {status}). Is it whole, still valid, and a key for this {'service' if alone else 'URL'}?"
        return _Heard(status, agents.Unready(why + (f" It said: {said}" if said and alone else ""), login), key_refused=True)
    if status in (402, 429):
        why, fix = f"The service takes no request now (HTTP {status}). The plan or credit there may be used up", WAIT
    elif status >= 500:
        why, fix = f"The service had a fault of its own (HTTP {status}). Try again in a while", WAIT
    elif status == 404 and alone:
        why = f"The service does not have that model (HTTP {status})"
    elif status in (200, 404, 405):
        why = (f"Something answers there, but not that model (HTTP {status}). The URL usually ends in /v1, and the name "
               "has to be one that the service lists")
    elif status:
        why = f"The service turned the request down (HTTP {status})"
    else:
        why = f"The model gave no answer that SIA can use: {out.output}"
        fix = WAIT if isinstance(out.stop, agents.Unavailable) else login
    why = f"{why}." + (f" It said: {said}" if said else "")
    if where != f"{section}.model":
        why, fix = f"{where} names the model {model}. {why}", \
            fix if fix == WAIT else f"Name a model that the service has in {where}, in {k.config.real}."
    return _Heard(status or (0 if out.stop else 200), agents.Unready(why, fix))


def _way(k, settings) -> str:
    """How SIA goes to the service, for a person whose connection there failed."""
    if not settings.by_proxy:
        return "SIA connects to it directly, not through a proxy."
    if proxy := launcher.network().proxy:
        return f"SIA goes there through {proxy.url}, the proxy that {k.config.real} names."
    return ("SIA connects to it directly. If this machine needs an HTTP proxy for that, stop here, write "
            f'"network": {{"proxy": "http://HOST:PORT"}} into {k.config.real}, and run this again.')


def _status(said: str) -> int:
    found = re.search(r"\bHTTP (\d{3})\b", said)
    return int(found[1]) if found else 0


ORDER_ROLES = ("implementer", "reviewer")
# Why no connection was made, by the name of the error the gateway gives.
NO_CONNECTION = {"gaierror": "no such host name was found", "ConnectionRefusedError": "nothing answers there",
                 "NoProxy": "nothing answers at the proxy", "ProxyRefused": "the proxy did not connect to it",
                 "SSLCertVerificationError": "its certificate is not valid, so nobody can tell whose it is",
                 "SSLError": "it does not speak https", "TimeoutError": "nothing answered in time",
                 **dict.fromkeys(("RemoteDisconnected", "ConnectionResetError", "BrokenPipeError", "SSLEOFError"),
                                 "the connection was closed before any answer")}


class _OneWord:
    """The program's own start with one thing to ask, without the note that sends an agent to its guide first."""

    def __init__(self, adapter: agents.Adapter) -> None:
        self.adapter = adapter
        self.name, self.settings, self.outcome = adapter.name, adapter.settings, adapter.outcome

    def launch(self, inst: launcher.Instance, prompt: str, budget: Decimal, resume: str | None = None) -> launcher.Launch:
        start = self.adapter.launch(inst, prompt, budget, resume)
        return dataclasses.replace(start, stdin=self.adapter.typed(prompt)) if start.stdin else start


def check(k, program: str, stopped=lambda: False, seconds: float = 0) -> agents.Unready | None:
    """Whether the program can work with this home's settings: None, or what is wrong and what a person does about it.

    First SIA itself asks the models of the two roles that every Order needs, and then the program does. What the service,
    the URL, the key or a model's name is at fault for shows at the first, so when the program then fails at the same one
    word in the sandbox, it is the program. OpenCode can be set to an interface that SIA's question does not use (api): then
    only the program asks. The tokens count for the day; with the day's used up, nothing is asked."""
    try:
        adapter = agents.from_config(k.config.checked().agent).adapters[program]
        if capped := adapter.capped(k, ""):
            return capped
        refused, asked = _ask_models(k, adapter)
        words = (_own_word(k, adapter, role, asked, stopped, seconds or TRY_SECONDS) for role in _roles(adapter.settings))
        return refused or next(filter(None, words), None)
    except limits.ConfigError as e:
        return agents.Unready(limits.refusal_reason(e))


def _roles(settings) -> tuple[str, ...]:
    """The roles to ask so that each model that every Order needs is asked once."""
    return ORDER_ROLES if len({agents.asked_for(settings, role)[0] for role in ORDER_ROLES}) > 1 else ORDER_ROLES[:1]


def _ask_models(k, adapter: agents.Adapter) -> tuple[agents.Unready | None, bool]:
    """SIA itself asks the models of the two roles that every Order needs: what is wrong with the first that does not answer,
    and whether the program's interface is one that this question uses."""
    if getattr(adapter.settings, "api", "chat") != "chat":
        return None, False
    refused = (_refusal(k, k.config, adapter.name, role) for role in _roles(adapter.settings))
    return next(filter(None, refused), None), True


def key_works(k, adapter: agents.Adapter) -> tuple[str, bool]:
    """For login_check.look, about a key that its service refused: what keeps it from working now, and whether that is the
    service refusing it again. "" for every other answer of the service: it takes the key, and whatever else is wrong there
    is for the next call to say. The model of the role whose call was refused is asked: a key may be good for one model alone.
    No program is started, but for the interface that SIA cannot ask itself."""
    role = login_check.broken(k).get(adapter.name, {}).get("role", "implementer")
    try:
        if getattr(adapter.settings, "api", "chat") != "chat":
            unready = check(k, adapter.name, k.stop_requested, login_check.KEY_SECONDS)
            status = _status(unready.why) if unready else 200
            heard = _Heard(status, unready, key_refused=status in (401, 403))
        else:
            heard = _one_word(k, k.config, adapter.name, role, k.stop_requested, login_check.KEY_SECONDS)
    except limits.ConfigError as e:
        return limits.refusal_reason(e), False
    if heard.key_refused:
        return f"The model service refused the key (HTTP {heard.status})", True
    return "" if heard.unready is None or 0 < heard.status < 500 else heard.unready.why, False


def spare(k, program: str) -> list[agents.Unready]:
    """What is wrong with the models that the settings name for the other roles. Orders go on without those."""
    settings = agents.from_config(k.config.checked().agent).adapters[program].settings
    named = getattr(settings, "models", {})
    works = {agents.asked_for(settings, role)[0] for role in ORDER_ROLES}
    return [refused for role in agents.MODELS if role not in ORDER_ROLES and role in named and named[role] not in works
            and (refused := _refusal(k, k.config, program, role))]


def _unknown(k, config, program: str) -> str:
    """What the program says when it does not know the model in config. Whatever else keeps it from working `sia doctor` says."""
    if launcher.SYSTEM == "linux" and launcher.linux_problem([program], k.config.raw().get("linux")):
        return ""
    try:
        adapter = agents.from_config({"adapter": program, **config.raw()}).adapters[program]
        _, out, _ = _asked_itself(k, config, adapter, ORDER_ROLES[0], lambda: False, TRY_SECONDS)
    except (limits.ConfigError, OSError):  # it is not installed, or cannot start here
        return ""
    return f"{out.output}." if isinstance(out.stop, agents.Gone) else ""


def _asked_itself(k, config, adapter: agents.Adapter, role: str, stopped, seconds: float) -> tuple[str, agents.CallOutcome, str]:
    """The program itself puts the one word to the role's model, in the sandbox and with the settings in config: how the call
    ended, what came of it, and what the program printed as errors. It works in a folder of its own under run/, with a name no
    longer than a Run's (a socket's path may only be so long), and leaves nothing there. One at a time: each clears what an
    earlier one left."""
    program, run = adapter.name, k.home / "run"
    with filelock.hold(k.kernel_dir / "state" / "doctor.lock"):
        for left in run.glob("d-*"):
            shutil.rmtree(left, ignore_errors=True)
        site = run / f"d-{secrets.token_hex(2)}"  # a new name each time: the port its gateway listens on comes from it
        inst = launcher.Instance(role, site / "ws", site / f"001-{role}", program, k.login_dir(program), k.keychain, k.sandbox_read)
        a = {"id": _name(), "log_dir": str(site / "log")}
        try:
            for folder in ("impl", "review"):
                (inst.attempt_dir / folder).mkdir(parents=True)
            inst.state_dir.mkdir()
            ending, out = calls.call(_no_run(k, config, stopped), a, _OneWord(adapter), inst, ONE_WORD, Decimal("1"),
                                     SimpleNamespace(call_timeout_seconds=seconds), lambda: float("inf"))
            printed = "".join(f.read_text(errors="replace")[-65536:] for f in (site / "log").glob("*.err"))
        finally:
            sandbox_run.kill_group(a.get("agent_pgid"), signal.SIGKILL)  # Ctrl-C came while it ran
            survivors.clear(inst.attempt_dir)
            shutil.rmtree(site, ignore_errors=True)
    return ending, out, printed


def _own_word(k, adapter: agents.Adapter, role: str, model_answers: bool, stopped, seconds: float) -> agents.Unready | None:
    ending, out, printed = _asked_itself(k, k.config, adapter, role, stopped, seconds)
    if ending == "ok":
        return None
    if isinstance(out.stop, agents.Cap):
        return agents.Unready(out.output, f"Raise that limit in {k.config.real}.")
    if isinstance(out.stop, (agents.Quota, agents.Unavailable)):
        return adapter.capped(k, "") or agents.Unready(out.output, WAIT)
    if agents.PORT_IN_USE.search(printed.strip()):
        return agents.Unready(out.output, "Try again: it then takes another port.")
    if out.stop or out.own_cause:  # the service again: it takes a question, and not what the program asks with it
        where, fix = agents.asked_for(adapter.settings, role)[1], login_check.what_to_do(k, adapter.name).strip()
        if isinstance(out.stop, agents.Gone) and where.endswith(f".models.{role}"):  # that login leaves this one as it is
            fix = f"Name another model in {where}, in {k.config.real}."
        return agents.Unready(out.output, fix)
    lines = [x for x in printed.splitlines() if x.strip()]
    last = next((x for x in reversed(lines) if re.search(r"\berror\b", x, re.I)), lines[-1] if lines else "")
    last = brief(agents.service_words(last, agents.read_key(adapter.settings.key_file)))
    why = f"it gave no answer in {seconds} seconds." if ending == "timeout" else out.output
    more = f" It printed: {last.rstrip('.')}." if last and last.removeprefix("Error: ") not in why else ""
    p = supply.program(adapter.name)
    return agents.Unready(
        f"{why}{more}" + (" The model itself answers, so what fails is the program." if model_answers else ""),
        f"Install it again, which also brings it up to date{f': {p.install}' if p.install else '.'}\n{p.whose}".strip())


def _name() -> str:
    return f"check-{int(time.time() * 1000)}"  # what the token record books it on: no Run, and never twice the same


def _no_run(k, config, stopped=lambda: False) -> SimpleNamespace:
    """The Kernel as a call sees it, for no Run: no record, and a stop only where the caller has one."""
    return SimpleNamespace(home=k.home, kernel_dir=k.kernel_dir, config=config, stop_requested=stopped,
                           record=SimpleNamespace(event=lambda *a, **kw: None), runs=SimpleNamespace(save=lambda a: None),
                           clear=lambda a, ws: survivors.clear(ws))
