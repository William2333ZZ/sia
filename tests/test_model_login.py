"""`sia cursor-login`: the model that Cursor works with is asked for, tried and stored, and the key is shown nowhere. And
the word that `sia doctor` has the program itself say.

It runs as a person runs it, in a terminal of its own, against a model service on this machine and a program that works
with it (tests/model_service.py). That program really starts in the sandbox and reaches the service through the Kernel's
gateway.

python3 -m unittest tests.test_model_login -v
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import agents, doctor, filelock, launcher, model_login, runs, supply
from kernel.supervisor import Kernel
from tests import at_terminal, model_service
from tests.model_service import FLASH, GEMINI, KEY, MODEL, NEWER, PREVIEW, google_says
from tests.test_gemini import Proxy
from tests.test_start import A_DAY, A_RUN, NAMED, SECRET, SERVICE, SIA, tree

FAIL = "FAIL"
LEFT_OUT = "its words are left out"
PROXY = "HTTP proxy for SIA"


def bare(text: str) -> str:
    return "".join(c for c in text if c.isalnum())


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a home's path may only be so long (model_login.no_room)
        self.addCleanup(tmp.cleanup)
        self.person = Path(os.path.realpath(tmp.name))
        self.home = self.person / "a home"
        self.service = model_service.Service(self)
        self.program = model_service.install(self.person, self.PROGRAM)
        self.config = doctor.make_home(self.home, None, 60, None, self.PROGRAM)
        self.credentials = self.home / "kernel/credentials"

    PROGRAM = "cursor"

    @property
    def stored(self) -> Path:
        return Path(self.raw()[self.PROGRAM]["key_file"])

    def raw(self) -> dict:
        return json.loads(self.config.read_text())

    def change(self, **settings) -> None:
        raw = self.raw()
        raw[self.PROGRAM].update(settings)
        self.config.write_text(json.dumps(raw))

    def everything(self) -> str:
        """Each file of the home that is not a key's own, as text."""
        return "".join(v.decode(errors="replace") for k, v in tree(self.home).items() if not k.startswith("kernel/credentials"))

    def login(self, *answers: tuple[str, str], **env: str) -> tuple[int, str]:
        env = {"HOME": str(self.person), "PATH": model_service.WITHOUT_THEM, "LANG": "en_US.UTF-8", **env}
        code, out = at_terminal.run([*SIA, "--home", str(self.home), f"{self.PROGRAM}-login"], list(answers), env, self.person)
        self.assertNotIn("Traceback", out)
        for text in (out, self.everything()):
            for i in range(len(bare(KEY)) - 7):
                self.assertNotIn(bare(KEY)[i:i + 8], bare(text), "a part of the key was shown or written")
        return code, out

    def doctor(self) -> tuple[int, str]:
        p = subprocess.run([*SIA, "--home", str(self.home), "doctor"], capture_output=True, text=True,
                           env={"HOME": str(self.person), "PATH": model_service.WITHOUT_THEM, "LANG": "en_US.UTF-8", "GOOGLE": self.service.google})
        self.assertNotIn("Traceback", p.stdout + p.stderr)
        self.assertNotIn(KEY, p.stdout + p.stderr)
        self.assertEqual(list((self.home / "run").glob("*")), [])
        return p.returncode, p.stdout

    def answers(self, address: str = "", model: str = "", key: str = "") -> list[tuple[str, str]]:
        return [(SERVICE, address), (SECRET, key), (NAMED, model)]

    LIMITS = [(A_RUN, "0.5"), (A_DAY, "30")]


class Asking(Case):
    def test_nothing_is_written_before_the_model_answered_and_then_all_of_it(self):
        before = self.raw()
        code, out = self.login((SERVICE, self.service.address), (SECRET, "zz-another-key"), *self.answers(model=MODEL), *self.LIMITS, (SERVICE, "n"))
        self.assertEqual((code, self.raw(), out.count("The service refused the key (HTTP 401)")), (runs.EXIT_PAUSED, before, 3), out)
        self.assertFalse(self.credentials.exists(), "the refused key is left behind")
        code, out = self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS)
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertEqual(self.raw()["cursor"], {"base_url": self.service.address, "key_file": str(self.stored), "model": MODEL,
                                                "limits": {"per_call": 500_000, "per_run": 500_000, "per_day": 30_000_000}})
        self.assertEqual((self.stored.read_text(), self.stored.stat().st_mode & 0o777, self.credentials.stat().st_mode & 0o777),
                         (KEY + "\n", 0o600, 0o700))
        self.assertEqual(self.stored.parent, self.credentials)
        self.assertEqual(len(self.service.asked), 1)

    def test_an_answer_that_cannot_be_right_is_asked_again_and_a_key_is_never_said_back(self):
        nothing = socket.create_server(("127.0.0.1", 0))
        closed = f"https://127.0.0.1:{nothing.getsockname()[1]}/v1"
        nothing.close()
        (self.person / "two.txt").write_text(f"key: {KEY}\n")
        a = self.service.address
        code, out = self.login(
            (SERVICE, a.replace("https", "http")), ("starting with https://", a + "?key=" + "x" * 9),
            ("starting with https://", "https://api..example.invalid/v1"), (SECRET, KEY), (SERVICE, closed), (SECRET, ""), (SERVICE, closed + "/x"),
            *((SECRET, x) for x in ("short", KEY[:12] + " " + KEY[12:], KEY + "\u00e9", "~/no-such-file", "~/two.txt", f'"{KEY}"')),
            (SERVICE, a), (SECRET, ""),
            (NAMED, "a model"), ("with no spaces", MODEL), (A_RUN, "many"), ("'many' is not a number", "20000000"), ("20,000,000 million tokens", "2"),
            (A_DAY, "1"), ("a day needs at least that", "2"))
        self.assertEqual((code, self.raw()["cursor"]["base_url"]), (runs.EXIT_OK, a), out)
        self.assertEqual(self.raw()["cursor"]["limits"], dict.fromkeys(("per_call", "per_run", "per_day"), 2 * 10 ** 6))
        self.assertEqual(out.count("That is no key"), 3, out)
        self.assertIn("That file cannot be read (No such file", out)
        self.assertIn("That file does not hold a key alone", out)
        self.assertEqual(out.count("FAIL  The URL cannot be reached: nothing answers there"), 2, out)
        self.assertIn("FAIL  The URL cannot be reached: no such host name was found. SIA connects to it directly, not through a proxy.", out)

    def test_what_is_wrong_with_the_key_is_said_before_the_next_question_and_the_same_one_again_goes_on(self):
        """A service may keep only its list of models from a key."""
        self.service.lists = (401, {"error": {"message": "not for you"}})
        code, out = self.login((SERVICE, self.service.address), (SECRET, KEY), (SERVICE, ""), (SECRET, ""), (NAMED, MODEL), *self.LIMITS)
        self.assertEqual((code, self.raw()["cursor"]["model"]), (runs.EXIT_OK, MODEL), out)
        first, again = out.split("  FAIL  The service refused the key (HTTP 401). Is it whole, still valid, and a key for this URL?\n\n")[1:]
        self.assertTrue(first.startswith("  Answer again. Enter keeps what you gave, and n stops.\n"), out)
        self.assertNotIn("Answer again", again)

    def test_a_service_that_says_nothing_when_it_is_asked_for_its_models_is_asked_for_the_one_word(self):
        self.service.has = lambda *a: (self.service.over.wait(9), (200, {}))[1]
        code, out = self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS,
                               FIRST="from kernel import model_login; model_login.LIST_SECONDS = 1")
        self.assertEqual((code, "It gave no list." in out, FAIL in out), (runs.EXIT_OK, True, False), out)

    def test_each_refusal_is_said_in_plain_words_with_what_the_service_said_of_it(self):
        ok = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}
        turned_down = "turned the request down (HTTP 400)"
        for broken, words, said in (
                ((401, {"error": {"message": f"Incorrect API key provided: {KEY[:12]}***"}}), "refused the key (HTTP 401)", ""),
                ((403, {"error": {"message": f"{KEY[-8:]} is not allowed"}}), "refused the key (HTTP 403)", ""),
                *(((400, {"error": {"message": f"no plan for {shown}"}}), turned_down, f"[{LEFT_OUT}")
                  for shown in (KEY[-9:], KEY[:5] + "****" + KEY[-4:], "****" + KEY[-4:], " ".join(KEY), KEY.upper(),
                                "\x1b[0m".join(KEY), "\u200b".join(KEY), "\u202e" + KEY[2:12])),
                ((400, {"error": {"message": "\x1b]0;a title\x07\x1b[2Junknown\x07 \u202e\x9b31mmodel\x1b[0m\r\nor plan"}}), turned_down,
                 "unknown model or plan\n"),
                ((302, "go on"), "redirects to another one", ""),
                ((404, "<html>no such page</html>"), "usually ends in /v1", ""),
                ((200, "<html>welcome</html>"), "usually ends in /v1", ""),
                ((402, {"error": {"message": "top up first"}}), "plan or credit", "top up first"),
                ((429, {"error": {"message": "slow down"}}), "plan or credit", "slow down"),
                ((503, {"error": {"message": "in repair"}}), "a fault of its own (HTTP 503)", "in repair"),
                ((200, {"choices": [{**ok["choices"][0], "finish_reason": "length"}]}), "gave no answer that SIA can use", "finish_reason length")):
            with self.subTest(status=broken[0], words=words):
                self.service.lists, self.service.closed = (404, "no such page"), {MODEL: broken}
                code, out = self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS, (SERVICE, "n"))
                told = out.split(FAIL)[1].split("\n")[0] + "\n"
                self.assertIn(words, told)
                self.assertIn(f" It said: {said}" if said else ".", told)
                self.assertEqual("It said" in told, bool(said), told)
                self.assertEqual((code, "cursor" in self.raw()), (runs.EXIT_PAUSED, False))

    def test_a_model_is_chosen_by_its_number_among_those_that_the_service_says_it_has(self):
        code, out = self.login((SERVICE, self.service.address), (SECRET, KEY), (NAMED, "3"), ("Write a number from 1 to 2", "0"),
                               ("Write a number from 1 to 2", "2"), *self.LIMITS)
        self.assertEqual((code, self.raw()["cursor"]["model"]), (runs.EXIT_OK, MODEL), out)
        self.assertRegex(out, rf"\n +1  another-1 +2  {MODEL}\n")
        many = {"data": [{"id": f"m-{i}"} for i in range(model_login.MOST_SHOWN)] + [{"id": MODEL}, {"id": "two words"}, {"id": 5}, "x", {}]}
        none = "It gave no list."
        for says, told in (((200, {**many, "data": many["data"][1:]}), f"60  {MODEL}"), ((200, many), "It has 61, too many to show here."),
                           ((404, "no"), none), ((200, {"data": 7}), none), ((200, {"data": [{"id": MODEL}], "more": "x" * 9_000_000}), none)):
            self.service.lists = says
            code, out = self.login((SERVICE, ""), (SECRET, ""), (NAMED, MODEL))
            self.assertEqual((code, "two words" in out, "or its number" in out), (runs.EXIT_OK, False, MODEL in told), out)
            self.assertIn(told, out)
            self.assertLessEqual(max((len(x) for x in out.splitlines() if re.match(" +[0-9]+  m-", x)), default=0), 80)

    def test_enter_takes_the_only_model_that_a_service_has_and_none_of_several(self):
        for has, enter, answers in (([MODEL], f" (Enter takes {MODEL})", [""]), (["m-1", MODEL], "", ["", MODEL])):
            self.service.lists = (200, {"data": [{"id": x} for x in has]})
            self.config.write_text(json.dumps({x: v for x, v in self.raw().items() if x != "cursor"}))
            code, out = self.login((SERVICE, self.service.address), (SECRET, KEY), *((NAMED, x) for x in answers), *self.LIMITS)
            self.assertEqual((code, self.raw()["cursor"]["model"]), (runs.EXIT_OK, MODEL), out)
            self.assertEqual(out.count(f"The model's name or its number{enter}: "), len(answers), out)

    def test_a_key_that_may_not_use_one_model_is_not_called_a_bad_key(self):
        self.service.closed = {MODEL: (403, {"error": {"message": "no access to this one"}})}
        code, out = self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS,
                               (SERVICE, ""), (SECRET, ""), (f"(Enter keeps {MODEL})", ""), (SERVICE, "n"))
        self.assertEqual(out.count(f"FAIL  The service does not let this key use {MODEL} (HTTP 403). It said: no access to this one\n"), 2, out)
        self.assertEqual((code, "refused the key" in out), (runs.EXIT_PAUSED, False), out)

    def test_a_key_can_come_from_a_file_which_is_copied(self):
        theirs = self.person / "my key.txt"
        for typed, held in (("'" + str(theirs) + "'", KEY + "\n"), ("~/my\\ key.txt", "\ufeff" + KEY + "\r\n")):  # as Windows saves it
            with self.subTest(typed=typed):
                theirs.write_text(held)
                code, out = self.login(*self.answers(self.service.address, MODEL, typed),
                                       *([] if "cursor" in self.raw() else self.LIMITS))
                self.assertEqual((code, self.stored.read_text(), theirs.read_text()), (runs.EXIT_OK, KEY + "\n", held.replace("\r\n", "\n")), out)
                self.assertEqual(self.stored.parent, self.credentials)

    def test_run_again_it_changes_what_is_answered_and_keeps_the_rest(self):
        self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS)
        self.change(models={"reviewer": "another", "triage": MODEL}, limits={"per_call": 1, "per_run": 2, "per_day": 3})
        before = self.raw()
        code, out = self.login(*self.answers())
        before["cursor"]["key_file"] = str(self.stored)
        self.assertEqual((code, self.raw(), self.stored.read_text()), (runs.EXIT_OK, before, KEY + "\n"), out)
        self.assertNotIn(A_RUN, out)
        self.assertIn(f"Cursor works with {MODEL} from now on, except as: reviewer (another).", out)

    def test_what_the_config_reader_refuses_is_asked_for_and_not_kept(self):
        self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS)
        self.change(limits={"per_call": 0, "per_run": 2, "per_day": 3}, model="two words", base_url="http://plain")
        code, out = self.login((SERVICE, ""), ("starting with https://", self.service.address), (SECRET, ""), (NAMED, MODEL), *self.LIMITS)
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertEqual(agents.cursor_settings(self.raw()["cursor"]).limits["per_run"], 500_000)

    def test_the_key_that_is_replaced_goes_and_a_file_of_the_persons_own_stays(self):
        theirs = self.person / "their-key"
        theirs.write_text(KEY + "\n")
        theirs.chmod(0o600)
        self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS)
        first = self.stored
        put_there = {"cursor-key", "cursor-key.txt", "cursor-key-backup", "claude-token"}  # by a person, or by another login
        for name in (*put_there, "cursor-key-0123abcd", ".cursor-key-0123abcd.77.tmp"):  # the last two: a killed one's
            (self.credentials / name).write_text("zz-an-older-key\n")
        self.login(*self.answers())
        self.assertNotEqual(self.stored, first)
        self.assertEqual({x.name for x in self.credentials.iterdir()}, {self.stored.name, *put_there})
        last = self.stored
        self.change(key_file=str(theirs))
        raw = {**self.raw(), "opencode": {"key_file": str(last)}}  # one key, and another program that uses its file
        self.config.write_text(json.dumps(raw))
        code, out = self.login(*self.answers())
        self.assertEqual((code, theirs.read_text(), self.stored.read_text()), (runs.EXIT_OK, KEY + "\n", KEY + "\n"), out)
        self.assertEqual({x.name for x in self.credentials.iterdir()}, {self.stored.name, last.name, *put_there})

    def test_stopped_at_the_switch_the_home_has_all_of_the_old_or_all_of_the_new(self):
        self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS)
        write, other = filelock.replace_text, "zz-the-next-key-9876543210"
        answers = (self.service.address + "/two", other, ["stand-in-2"])

        def stops(before: bool, error: type):
            def replace(path, text):
                if path == self.config and before:
                    raise error
                write(path, text)
                if path == self.config:
                    raise error
            return replace
        for before, error in ((True, KeyboardInterrupt), (True, OSError), (False, KeyboardInterrupt)):
            with self.subTest(before=before, error=error.__name__), mock.patch.object(model_login, "_one_word", lambda *a, **kw: model_login._Heard(200)), \
                    mock.patch.object(model_login, "_listed", lambda *a: agents.Listed()), \
                    mock.patch.object(model_login, "ask", side_effect=answers), mock.patch.object(model_login, "say"), \
                    mock.patch.object(filelock, "replace_text", stops(before, error)):
                was = self.raw(), self.stored
                code, said = model_login.sign_in(Kernel(self.home), "cursor-login")
                now = self.raw()["cursor"]
                self.assertNotEqual(code, runs.EXIT_OK)
                self.assertEqual("Nothing was stored" in said, before, said)
                self.assertEqual(self.raw() == was[0], before)
                self.assertEqual((now["base_url"], self.stored.read_text().strip()),
                                 (self.service.address, KEY) if before else (answers[0], other))
                self.assertEqual(list(self.credentials.iterdir()), [self.stored])

    def test_a_config_or_a_token_record_that_cannot_be_read_ends_it_in_plain_words(self):
        self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS)
        was, tokens = self.raw(), self.home / "kernel/state/tokens.json"
        tokens.write_text("{")
        code, out = self.login(*self.answers())
        self.assertEqual((code, self.raw(), list(self.credentials.iterdir())), (runs.EXIT_REFUSED, was, [self.stored]), out)
        self.assertRegex(out, r"The token record \S.*tokens\.json is broken.*\nNothing was stored\.")
        tokens.unlink()
        self.service.answer = lambda *a: (self.config.write_text("{"), model_service.Service.answer(self.service, *a))[1]
        kept = self.stored
        code, out = self.login(*self.answers())
        self.assertEqual((code, self.config.read_text(), list(self.credentials.iterdir())), (runs.EXIT_REFUSED, "{", [kept]), out)
        self.assertRegex(out, r"The Kernel config cannot be read .*\nNothing was stored\.")

    def test_of_two_at_once_each_stores_only_what_it_tried(self):
        right, answers = model_service.Service.answer, []
        self.service.answer = lambda path, login, body: (  # the wrong one is refused while the right one is still tried
            time.sleep(3 if login == f"Bearer {KEY}" else 0), right(self.service, path, login, body))[1]

        def login(key: str, wait: float, *rest) -> None:
            time.sleep(wait)
            answers.append((key, *self.login((SERVICE, self.service.address), (SECRET, key), *rest)))
        both = [threading.Thread(target=login, args=x) for x in (
            (KEY, 0, (NAMED, MODEL), *self.LIMITS), ("zz-a-key-that-is-wrong", 0.5, *self.answers(model=MODEL), *self.LIMITS, (SERVICE, "n")))]
        for t in both:
            t.start()
        for t in both:
            t.join()
        ended = {key: (code, "Nothing was stored" in out) for key, code, out in answers}
        self.assertEqual(ended, {KEY: (runs.EXIT_OK, False), "zz-a-key-that-is-wrong": (runs.EXIT_PAUSED, True)}, answers)
        self.assertEqual((self.stored.read_text(), list(self.credentials.iterdir())), (KEY + "\n", [self.stored]))

    def test_a_key_longer_than_a_terminals_line_can_be_pasted(self):
        key, self.service.lists = "zz-" + "0123456789abcdef" * 200, (404, "no such page")
        self.service.answer = lambda path, login, body: model_service.Service.answer(
            self.service, path, f"Bearer {KEY}" if login == f"Bearer {key}" else "Bearer another", body)
        code, out = self.login(*self.answers(self.service.address, MODEL, "zz-typed\x15wrong\x7f\x7f\x7f\x7f\x7f" + key), *self.LIMITS)
        self.assertEqual((code, self.stored.read_text()), (runs.EXIT_OK, key + "\n"), out)

    def test_a_service_that_hangs_up_is_named_without_a_word_of_python(self):
        def hangs_up(*a):
            raise ConnectionAbortedError
        self.service.answer, self.service.server.handle_error = hangs_up, lambda *a: None
        code, out = self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS, (SERVICE, "n"))
        self.assertIn("FAIL  The URL cannot be reached: the connection was closed before any answer.", out)

    def test_without_a_config_that_can_be_read_it_says_that_and_asks_nothing(self):
        self.config.write_text('{"agent": ')
        code, out = self.login()
        self.assertEqual((code, SERVICE in out, "network" in out), (runs.EXIT_REFUSED, False, False), out)
        self.assertIn(f"The Kernel config {self.config} cannot be read (", out)
        self.config.unlink()
        self.assertRegex(self.login()[1], "^There is no SIA home at .*a home. `sia start` makes one.")

    def test_a_home_where_nobody_is_that_program_is_told_so(self):
        raw = self.raw()
        raw["agent"] = {"slots": [{"implementer": "claude-code", "reviewer": "claude-code"}]}
        self.config.write_text(json.dumps(raw))
        code, out = self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS)
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertIn("But Cursor does no work in this home yet. `sia start --agent cursor` has it take over.", out)

    def test_a_redirect_is_named_and_not_followed(self):
        other = model_service.Service(self)
        self.service.broken, self.service.points = (307, ""), other.address + "/chat/completions"
        code, out = self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS, (SERVICE, "n"))
        self.assertRegex(out, r"FAIL  The service's address redirects to another one.*the final address\.\n")
        self.assertEqual((code, other.asked), (runs.EXIT_PAUSED, []))

    def test_ctrl_c_while_the_model_is_asked_leaves_the_home_as_it_was(self):
        before = self.raw()
        waits = threading.Event()
        self.addCleanup(waits.set)
        self.service.answer = lambda *a: (waits.wait(60), (503, ""))[1]
        code, out = self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS, ("one word", "\x03"))
        self.assertEqual((code, self.raw(), list(self.credentials.glob("*"))), (runs.EXIT_PAUSED, before, []), out)
        self.assertIn("Nothing was stored", out)

    def test_without_a_terminal_it_asks_nothing_and_shows_no_key(self):
        p = subprocess.run([*SIA, "--home", str(self.home), "cursor-login"], input=KEY + "\n", capture_output=True, text=True,
                           env={"HOME": str(self.person), "PATH": os.environ["PATH"]})
        self.assertEqual(p.returncode, runs.EXIT_PAUSED, p.stdout + p.stderr)
        self.assertIn("no terminal to ask in", p.stdout)


class WithGoogle(Case):
    """`sia antigravity-login`: there is one service, so no address is asked for, and Google words its refusals in its own way."""
    PROGRAM = "antigravity"

    def setUp(self) -> None:
        super().setUp()
        if sys.platform == "linux":  # else SIA does not start this program there, and stores what the service takes
            self.config.write_text(json.dumps({**self.raw(), "linux": {"experimental": ["antigravity"]}}))

    def login(self, *answers: tuple[str, str], **env: str) -> tuple[int, str]:
        return super().login(*answers, **{"GOOGLE": self.service.google, **env})

    def test_a_model_that_does_not_answer_is_no_fault_of_the_key_and_the_next_one_is_asked(self):
        soon = "from kernel import model_login; model_login.NEXT_SECONDS = 1"
        for model, words in ((None, f"{GEMINI} did not answer within 1 seconds. The service itself answers, so this model may be too busy."),
                             (google_says(403, "PERMISSION_DENIED", "not for this project"),
                              f"The service does not let this key use {GEMINI} (HTTP 403). It said: not for this project"),
                             (google_says(429, "RESOURCE_EXHAUSTED", "limit: 0"), "The service takes no request now (HTTP 429)."),
                             (google_says(503, "UNAVAILABLE", "overloaded"), "The service had a fault of its own (HTTP 503).")):
            with self.subTest(words):
                self.service.closed = {GEMINI: model}
                self.config.write_text(json.dumps({x: v for x, v in self.raw().items() if x != "antigravity"}))
                code, out = self.login((SECRET, KEY), (NAMED, ""), *self.LIMITS, FIRST=soon)
                self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, FLASH), out)
                self.assertIn(words.strip(), out.split(FAIL)[1])
                self.assertLess(out.index(f"SIA now asks {GEMINI}"), out.index(f"SIA now asks {FLASH}"))
                self.assertIn(f"Antigravity works with {FLASH} from now on.", out)

    def test_when_none_of_them_answers_enter_asks_them_once_more(self):
        self.service.closed = dict.fromkeys((GEMINI, FLASH), google_says(503, "UNAVAILABLE", "overloaded"))
        code, out = self.login((SECRET, KEY), (NAMED, ""), *self.LIMITS, (SECRET, ""), (f"(Enter takes {GEMINI}, or the next", "n"))
        self.assertEqual((code, out.count(FAIL), "antigravity" in self.raw()), (runs.EXIT_PAUSED, 2, False), out)

    def test_a_model_that_was_chosen_is_the_only_one_asked(self):
        self.service.closed = {GEMINI: google_says(503, "UNAVAILABLE", "overloaded")}
        for chosen in ("1", GEMINI):
            code, out = self.login((SECRET, KEY), (NAMED, chosen), *self.LIMITS, (SECRET, "n"))
            self.assertEqual((code, out.count("SIA now asks"), "takes 90 seconds at most" in out), (runs.EXIT_PAUSED, 1, True), out)

    def test_it_offers_what_google_has_for_this_key_and_what_suits_when_google_does_not_say(self):
        code, out = self.login((SECRET, KEY), (NAMED, "2"), *self.LIMITS)
        self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, FLASH), out)
        self.assertRegex(out, rf"\n +1  {GEMINI}\s+2  {FLASH}\s*\n(?!.*gemini-3\.6-flash)")
        for says in ((503, "no"), (200, "<html>"), (200, {"models": {"name": 1}}), (200, {"models": [3, {"name": None, "supportedGenerationMethods": 7}]})):
            self.service.lists = says
            code, out = self.login((SECRET, ""), (f"(Enter keeps {FLASH})", "1"))
            self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, GEMINI), out)
            self.assertIn("3  gemini-3.6-flash", out)
            self.change(model=FLASH)
        self.service.lists = None
        code, out = self.login((SECRET, ""), (f"(Enter keeps {FLASH})", ""))
        self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, FLASH), out)
        self.assertNotIn("But Antigravity does no work in this home yet", out)
        self.config.write_text(json.dumps({**self.raw(), "agent": {"slots": [{"implementer": "claude-code", "reviewer": "claude-code"}]}}))
        self.assertIn("But Antigravity does no work in this home yet. `sia start --agent antigravity` has it take over.",
                      self.login((SECRET, ""), (NAMED, ""))[1])

    def test_none_of_several_others_is_taken_by_itself(self):
        """Google renamed them all, say: which one shall do the work is for the person to say."""
        self.service.lists = (200, {"models": [{"name": f"models/{x}", "supportedGenerationMethods": ["generateContent"]} for x in (NEWER, PREVIEW)]})
        code, out = self.login((SECRET, KEY), ("The model's name or its number: ", ""), ("The model's name or its number: ", "2"), *self.LIMITS)
        self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, "gemini-3.1-pro"), out)

    def test_a_model_that_its_program_does_not_know_leads_on_to_the_next(self):
        code, out = self.login((SECRET, KEY), (NAMED, ""), *self.LIMITS, FIRST="import dataclasses; from kernel import supply; supply.PROGRAMS["
                               f"'antigravity'] = dataclasses.replace(supply.PROGRAMS['antigravity'], models=('{NEWER}', '{GEMINI}'))")
        self.assertEqual((code, self.raw()["antigravity"]["model"], out.count(FAIL)), (runs.EXIT_OK, GEMINI, 1), out)
        self.assertIn(f"FAIL  Antigravity does not know the model {NEWER}, only ", out)

    def test_it_asks_for_no_address_and_enter_takes_the_usual_model(self):
        code, out = self.login((SECRET, KEY), (NAMED, ""), *self.LIMITS)
        self.assertEqual((code, SERVICE in out), (runs.EXIT_OK, False), out)
        self.assertEqual(([model for model, _ in self.service.asked], self.service.asked[0][1]), ([GEMINI] * 2, model_login.ONE_WORD),
                         "SIA itself asks the service, and then the program does")
        self.assertEqual(self.raw()["antigravity"], {
            "base_url": "https://generativelanguage.googleapis.com", "key_file": str(self.stored), "model": GEMINI,
            "limits": {"per_call": 500_000, "per_run": 500_000, "per_day": 30_000_000}})
        self.assertIn("https://aistudio.google.com/apikey", out)
        self.assertIn(f"Antigravity works with {GEMINI} from now on.", out)
        self.assertIn("`sia antigravity-login` changes the model or the key.", out)

    def test_a_refused_key_and_a_model_that_is_none_are_said_so_and_asked_again(self):
        refused = ("The service refused the key (HTTP 400). Is it whole, still valid, and a key for this service? "
                   "It said: API key not valid. Please pass a valid API key.")
        code, out = self.login((SECRET, KEY + "x"), (SECRET, ""), (NAMED, "gemini 4"), ("with no spaces", ""), *self.LIMITS,
                               (SECRET, KEY), (NAMED, "gemini-0"), (SECRET, ""), (NAMED, GEMINI))
        self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, GEMINI), out)
        self.assertEqual([x.split("\n")[0].strip() for x in out.split(FAIL)[1:]], [
            refused, refused, refused, "The service does not have that model (HTTP 404). It said: models/gemini-0 is not found for API version v1beta"])
        self.assertEqual(out.count("Answer again."), 3)

    def test_what_google_says_of_a_key_is_shown_with_the_whole_address_to_go_to(self):
        there = "https://console.example.invalid/" + "x" * 200 + "?project=1"
        self.service.lists = google_says(403, "PERMISSION_DENIED", f"This project may not use it yet. Allow it at {there} and try again.")
        code, out = self.login((SECRET, KEY), (SECRET, "n"))
        self.assertEqual((code, f"(HTTP 403). Is it whole, still valid, and a key for this service? It said: This project may not use it yet. "
                                f"Allow it at {there} and try again." in out), (runs.EXIT_PAUSED, True), out)

    def test_a_model_that_google_has_and_its_program_does_not_know_is_asked_again(self):
        code, out = self.login((SECRET, KEY), (NAMED, NEWER), *self.LIMITS, (SECRET, ""), (NAMED, PREVIEW), (SECRET, ""), (NAMED, "gemini-3.1-pro"))
        self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, "gemini-3.1-pro"), out)
        self.assertEqual([x.split("\n")[0].strip() for x in out.split(FAIL)[1:]], [
            f"Antigravity does not know the model {name}, only gemini-4-neon, gemini-4-hydrogen, gemini-3.8-flash, gemini-3.1-pro. "
            "After `agy update` it may know more." for name in (NEWER, PREVIEW)])
        self.assertEqual(list((self.home / "run").glob("*")), [])

    def test_the_doctor_tries_each_model_that_an_order_needs_in_the_program_too(self):
        self.login((SECRET, KEY), (NAMED, ""), *self.LIMITS)
        for models, asked in (({}, [GEMINI]), ({"reviewer": "gemini-3.1-pro"}, [GEMINI, PREVIEW])):
            self.change(models=models)
            self.service.asked.clear()
            code, out = self.doctor()
            self.assertEqual((code, [model for model, _ in self.service.asked]), (0, asked * 2), out)
        config, command = re.escape(str(self.config)), (
            rf"Run `sia --home '{re.escape(str(self.home))}' antigravity-login` in a terminal: it asks for the key and the model again, and for an HTTP proxy")
        for changed, fix in (({"model": NEWER, "models": {}}, command),
                             *(({"model": GEMINI, "models": {role: NEWER}}, rf"Name another model in antigravity\.models\.{role}, in {config}\.")
                               for role in model_login.ORDER_ROLES)):
            with self.subTest(changed):
                self.change(**changed)
                code, out = self.doctor()
                self.assertRegex(out, rf"FAIL  Antigravity cannot work: Antigravity does not know the model {NEWER}, only .*\n        fix: {fix}")
                self.assertEqual(code, 1, out)

    def test_one_at_a_time_asks_the_program(self):
        """Each clears what an earlier one left behind, so a doctor beside the login would take its folder away."""
        alone = ("import fcntl; from kernel import calls; call = calls.call\n"
                 "def watched(k, *rest):\n"
                 "    with open(k.kernel_dir / 'state' / 'doctor.lock') as f:\n"
                 "        try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                 "        except BlockingIOError: return call(k, *rest)\n"
                 "    raise SystemExit('another one could ask now')\n"
                 "calls.call = watched")
        code, out = self.login((SECRET, KEY), (NAMED, ""), *self.LIMITS, FIRST=alone)
        self.assertEqual((code, len(self.service.asked)), (runs.EXIT_OK, 2), out)

    def test_a_program_that_cannot_start_keeps_no_settings_from_being_stored(self):
        """`sia doctor` says what is wrong with it."""
        stops = "from kernel import calls, limits\ndef stop(*a, **kw): raise {}\ncalls.call = stop"
        code, out = self.login((SECRET, KEY), (NAMED, NEWER), *self.LIMITS, FIRST=stops.format("limits.NoRunMayStart('no sandbox')"))
        self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, NEWER), out)
        code, out = self.login((SECRET, ""), (NAMED, GEMINI), FIRST=stops.format("FileNotFoundError(2, 'No such file')"))
        self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, GEMINI), out)
        self.program.unlink()
        code, out = self.login((SECRET, ""), (NAMED, NEWER))
        self.assertEqual((code, self.raw()["antigravity"]["model"]), (runs.EXIT_OK, NEWER), out)

    def test_a_connection_that_fails_says_which_way_sia_took(self):
        nothing, silent = (socket.create_server(("127.0.0.1", 0)) for _ in range(2))
        self.addCleanup(silent.close)
        closed, mute = (f"127.0.0.1:{x.getsockname()[1]}" for x in (nothing, silent))
        nothing.close()
        for proxy, words, asks in (
                (None, "nothing answers there. SIA connects to it directly, and some machines need an HTTP proxy for that.", "Enter to connect directly"),
                (f"http://{closed}", f"nothing answers at the proxy. SIA goes there through the proxy http://{closed}.", f"Enter keeps http://{closed}"),
                (f"http://{mute}", f"nothing answered in time. SIA goes there through the proxy http://{mute}.", f"Enter keeps http://{mute}")):
            self.config.write_text(json.dumps({**self.raw(), "network": {"proxy": proxy}}))
            code, out = self.login((SECRET, KEY), (f"HTTP proxy for SIA, as http://HOST:PORT ({asks}", "n"), GOOGLE=closed,
                                   FIRST="from kernel import model_login; model_login.LIST_SECONDS = 1")
            self.assertIn(f"FAIL  The service cannot be reached: {words}\n", out)
            self.assertEqual((code, self.raw()["network"], "antigravity" in self.raw()), (runs.EXIT_PAUSED, {"proxy": proxy}, False), out)

    def test_where_the_connection_fails_it_asks_for_the_proxy_and_stores_it_with_the_rest(self):
        gone, proxy = socket.create_server(("127.0.0.1", 0)), Proxy(self, self.service.server.server_port)
        closed, was = f"127.0.0.1:{gone.getsockname()[1]}", self.raw()
        gone.close()
        code, out = self.login((SECRET, KEY), (PROXY, "socks5://x:1"), ("A SOCKS proxy does not work", proxy.url), (SECRET, "n"), GOOGLE=closed)
        self.assertEqual((code, self.raw()), (runs.EXIT_PAUSED, was), out)
        code, out = self.login((SECRET, KEY), (PROXY, proxy.url), (SECRET, ""), (NAMED, ""), *self.LIMITS, GOOGLE=closed)
        self.assertEqual((code, self.raw()), (runs.EXIT_OK, {**was, "network": {"proxy": proxy.url}, "antigravity": self.raw()["antigravity"]}), out)
        self.assertIn(f"  SIA goes out through the proxy {proxy.url} from now on.\n", out)
        self.assertEqual({line.split()[1] for line, _ in proxy.asked}, {"generativelanguage.googleapis.com:443"})
        self.config.write_text(json.dumps({**self.raw(), "network": {"proxy": f"http://{closed}"}}))
        code, out = self.login((SECRET, ""), (f"Enter keeps http://{closed}; type none", "none"), (SECRET, ""), (NAMED, ""))
        self.assertEqual((code, self.raw()["network"], "  SIA goes out directly from now on.\n" in out), (runs.EXIT_OK, {"proxy": None}, True), out)
        code, out = self.login((SECRET, ""), (NAMED, ""))
        self.assertEqual((code, "SIA goes out" in out), (runs.EXIT_OK, False), out)

    def test_the_same_proxy_and_key_again_go_on_to_the_model(self):
        """A service may be out of reach for its list alone."""
        gone = socket.create_server(("127.0.0.1", 0))
        closed = f"127.0.0.1:{gone.getsockname()[1]}"
        gone.close()
        code, out = self.login((SECRET, KEY), (PROXY, ""), (SECRET, ""), (NAMED, GEMINI), *self.LIMITS, (PROXY, "n"), GOOGLE=closed)
        self.assertEqual((code, out.count("FAIL  The service cannot be reached: nothing answers there.")), (runs.EXIT_PAUSED, 3), out)

    def test_settings_that_a_person_wrote_wrong_are_named(self):
        self.config.write_text(json.dumps({**self.raw(), "antigravity": {"models": 5}}))
        code, out = self.login((SECRET, KEY))
        self.assertEqual((code, self.credentials.exists()), (runs.EXIT_REFUSED, False), out)
        self.assertIn("antigravity.models", out)

    def test_a_key_that_google_no_longer_takes_stays_a_login_problem(self):
        self.login((SECRET, KEY), (NAMED, ""), *self.LIMITS)
        k = Kernel(self.home)
        k.config.read_machine()
        settings = agents.antigravity_settings(self.raw()["antigravity"])
        adapter = SimpleNamespace(name="antigravity", settings=settings)
        host, _, port = self.service.google.partition(":")
        with mock.patch("http.client.HTTPSConnection", lambda *there, timeout, context: HTTPConnection(host, int(port), timeout=timeout)):
            self.assertEqual(model_login.key_works(k, adapter), ("", False))
            self.stored.write_text("zz-a-key-from-last-year\n")
            self.assertEqual(model_login.key_works(k, adapter), ("The model service refused the key (HTTP 400)", True))


class ANewHome(Case):
    def test_where_the_path_leaves_no_room_for_a_call_no_home_is_made(self):
        for far, fits in ((61, True), (62, False)):
            home = Path("/tmp") / ("x" * (far - len("/tmp/")))
            self.assertEqual(model_login.no_room(home, "cursor") == "", fits)
            self.assertEqual(model_login.no_room(home, "claude-code"), "")
            longest = home / "run" / "a-10000" / "001-implementer" / agents.GATEWAY_SOCKET
            self.assertEqual(len(str(longest)) <= agents.SOCKET_PATH_MAX, fits)
        p = subprocess.run([*SIA, "init", str(self.person / ("y" * 60)), "--minutes", "60"], capture_output=True, text=True)
        self.assertEqual((p.returncode, (self.person / ("y" * 60)).exists()), (2, False))
        self.assertIn("is too long: Cursor needs a home", p.stderr)

    def test_until_it_has_a_model_doctor_and_serve_name_the_command(self):
        env = {"HOME": str(self.person), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8"}
        for command, code in ((["doctor"], 1), (["serve", "--until-idle"], 2)):
            p = subprocess.run([*SIA, "--home", str(self.home), *command], env=env, capture_output=True, text=True)
            self.assertEqual(p.returncode, code, p.stdout + p.stderr)
            self.assertIn("cursor-login", p.stdout)
            self.assertNotIn("Traceback", p.stdout + p.stderr)
        p = subprocess.run([*SIA, "--home", str(self.home), "status"], env=env, capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stderr), (0, ""), p.stdout)


class OneWord(Case):
    """model_login.check, as `sia doctor` and `sia start` run it."""

    def setUp(self) -> None:
        super().setUp()
        code, out = self.login(*self.answers(self.service.address, MODEL, KEY), *self.LIMITS)
        self.assertEqual(code, runs.EXIT_OK, out)
        self.service.asked.clear()

    def test_the_program_reaches_its_model_from_the_sandbox_and_gets_no_real_key(self):
        self.program.write_text(self.program.read_text().replace(
            'said["api_key"]}', 'said["api_key"]}, method="POST"').replace("sys.stdin.read()", 'sys.stdin.read() + " " + config'))
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertIn("ok    Cursor reaches its model and answers in the sandbox", out)
        _, (model, prompt) = self.service.asked  # SIA's own question first, then the program's
        self.assertTrue(prompt.startswith("Reply with one word: ok "), "it was sent to its guide first")
        self.assertNotIn(KEY, prompt)
        used = json.loads((self.home / "kernel/state/tokens.json").read_text())
        self.assertEqual(used["used"], 39, "the three questions count for the day")

    def test_a_key_that_no_longer_works_fails_with_the_command_that_changes_it(self):
        self.stored.write_text("zz-a-key-from-last-year\n")
        code, out = self.doctor()
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"FAIL  Cursor cannot work: The service refused the key \(HTTP 401\).*\n        fix: Run `sia --home '.*' cursor-login`")

    def test_the_fix_goes_with_what_is_at_fault(self):
        """Each time the service or the program is at fault, and never the settings: cursor-login would change nothing."""
        right, sound = model_service.Service.answer, self.program.read_text()

        def service(status: int, message: str = "no", after: int = 0, times: int = 99):
            """It answers so, that many times, once it has answered as many questions as after says."""
            asked = []
            return lambda *a: (asked.append(a), (status, {"error": {"message": message}}) if after < len(asked) <= after + times else right(self.service, *a))[1]
        shows = 'sys.exit("Error: " + json.load(e)["error"]["message"])'
        says_status = 'sys.exit("Error: " + json.dumps({"message": json.load(e)["error"]["message"], "http_status": e.code}, indent=2))'
        told = 'sys.exit(f"Error: the model cannot be reached: {e}")'
        old = sound.replace('if "--version"', """if "-p" in sys.argv or "--print" in sys.argv or len(sys.argv) > 3:
    sys.exit("error: unexpected argument '--no-memory' found\\n\\nUsage: agent-host [OPTIONS]")
if "--version\"""", 1)
        busy = f"#!{sys.executable}\nimport sys\nsys.exit(\"OSError: [Errno 48] Address already in use (while attempting to bind on address ('127.0.0.1', 23456))\")\n"
        install, wait = "Install it again.*x\\.ai", "SIA needs no change for this"
        for name, answer, program, why, fix in (
                ("no credit", service(429), sound, r"takes no request now \(HTTP 429\)", wait),
                ("an outage", service(500), sound, r"a fault of its own \(HTTP 500\)", wait),
                ("no such model", lambda *a: (503, {"error": {"code": "model_not_found", "message": "No available channel"}}), sound,
                 r"not that model \(HTTP 503\).* It said: No available channel", "Run `sia .*cursor-login`"),
                ("an outage after the first question", service(500, after=1), sound, "Its endpoint answered HTTP 500 once", wait),
                ("too old", service(500, after=9), old, "It printed: error: unexpected argument '--no-memory' found", install),
                ("wrong program", service(500, after=9), "#!/bin/sh\necho 'Error: Please run agent login first' >&2\nexit 1\n", "Please run agent login first", install),
                ("port", service(500, after=9), busy, "port 23456", "Try again: it then takes another port"),
                ("closed since", service(400, "this account is closed", after=1), sound, "Not even one word goes through.* It may be the account there", "Run `sia .*cursor-login`"),
                ("no tools", service(400, "tools are not supported", after=1, times=1), sound.replace(told, says_status), "tools are not supported", "Run `sia .*cursor-login`"),
                ("masked", service(400, f"no plan for {KEY[:5]}****{KEY[-4:]}", after=1, times=1), sound.replace(told, shows), LEFT_OUT, install),
                ("codes", service(400, "\x1b[2Jno \u202eplan\x1b[0m", after=1, times=1), sound.replace(told, shows), "Cursor said: no plan\\.", install)):
            with self.subTest(name):
                self.service.answer = answer
                self.program.write_text(program)
                code, out = self.doctor()
                found = re.search(r"FAIL  Cursor cannot work: (.*)\n        fix: (.*)\n", out)
                self.assertRegex(found[1], why)
                self.assertRegex(found[2], fix)
                self.assertEqual("cursor-login" in out, "cursor-login" in fix, out)
                for wrong in ("process log", "Approve the Order", KEY[-4:], KEY[:5]):
                    self.assertNotIn(wrong, found[0])
                self.assertEqual((code, out.replace("\n", "").isprintable()), (1, True))

    def test_the_days_limit_used_up_is_no_fault_of_the_login(self):
        self.change(limits={"per_call": 10, "per_run": 10, "per_day": 10})
        code, out = self.doctor()
        self.assertEqual((code, self.service.asked), (0, []), out)
        self.assertRegex(out, r"note  Cursor was not asked: Cursor used 13 tokens and reached the per day limit .*\n        fix: .*raise that limit in")
        self.assertNotIn("cursor-login", out)

    def test_each_model_that_a_role_has_is_tried_once(self):
        self.change(models={"implementer": MODEL, "reviewer": MODEL, "triage": MODEL})
        self.assertEqual(self.doctor()[0], 0)
        self.assertEqual(len(self.service.asked), 2, "one model, asked once, and once more by the program")
        self.change(models={"reviewer": "gone-3"})
        code, out = self.doctor()
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"FAIL  Cursor cannot work: cursor\.models\.reviewer names the model gone-3.*not that model \(HTTP 404\)"
                              r".*\n        fix: Name a model that the service has in cursor\.models\.reviewer, in ")

    def test_a_model_that_no_order_needs_does_not_fail_a_home_that_works(self):
        self.change(model="never-asked", models={"implementer": MODEL, "reviewer": MODEL})  # as homes made by hand are
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertNotIn("never-asked", out)
        self.change(models={"implementer": MODEL, "reviewer": MODEL, "keeper": "gone-3"})
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"note  Orders do not need this model: cursor\.models\.keeper names the model gone-3.*\n"
                              r"        fix: Name a model that the service has in cursor\.models\.keeper, in ")

    def test_two_at_once_do_not_disturb_each_other(self):
        self.program.write_text(self.program.read_text().replace("body = ", "import time; time.sleep(1.5)\nbody = ", 1))
        env = {"HOME": str(self.person), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8"}
        both = [subprocess.Popen([*SIA, "--home", str(self.home), "doctor"], env=env, stdout=subprocess.PIPE, text=True) for _ in range(2)]
        for p in both:
            out = p.communicate(timeout=120)[0]
            self.assertEqual(p.returncode, 0, out)
        self.assertEqual(list((self.home / "run").glob("*")), [])

    def test_a_token_record_that_cannot_be_read_is_not_taken_for_a_login(self):
        (self.home / "kernel/state/tokens.json").write_text("{")
        code, out = self.doctor()
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"FAIL  Cursor cannot work: The token record .* is broken")
        self.assertNotIn("cursor-login", out)

    def test_a_key_that_others_can_read_is_not_used(self):
        self.stored.chmod(0o644)
        code, out = self.doctor()
        self.assertEqual((code, self.service.asked), (1, []), out)
        self.assertRegex(out, f"FAIL  .*{re.escape(str(self.stored))}.*mode 600")

    def test_a_home_with_a_section_written_by_hand_needs_nothing_new(self):
        raw = self.raw()
        del raw["cursor"]["model"]  # as the first ones were
        raw["cursor"]["limits"] = {"per_call": 10 ** 6, "per_run": 10 ** 6, "per_day": 10 ** 6}
        self.config.write_text(json.dumps(raw))
        self.assertEqual(model_login.missing(Kernel(self.home)), "")
        self.assertEqual(agents.cursor_settings(raw["cursor"]).model, "MiniMax-M4")

    def test_a_key_file_outside_the_home_and_a_model_for_each_role_work_as_they_are(self):
        theirs = self.person / "mine" / "model.key"
        theirs.parent.mkdir()
        self.stored.rename(theirs)
        self.change(key_file=str(theirs), models=dict.fromkeys(agents.MODELS, MODEL), model="never-asked")
        before = self.config.read_bytes(), theirs.read_bytes()
        code, out = self.doctor()
        self.assertEqual((code, [m for m, _ in self.service.asked]), (0, [MODEL] * 2), out)
        code, out = self.login((SERVICE, "\x03"))
        self.assertEqual((code, (self.config.read_bytes(), theirs.read_bytes())), (runs.EXIT_PAUSED, before), out)
        code, out = self.login((SERVICE, ""), (SECRET, ""), (NAMED, MODEL))
        self.assertEqual((code, theirs.read_text(), self.stored.parent), (runs.EXIT_OK, KEY + "\n", self.credentials), out)

    def test_a_program_that_does_not_answer_is_ended(self):
        self.program.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(600)\n")
        with mock.patch.object(model_login, "TRY_SECONDS", 2), mock.patch.object(launcher, "HOME", self.person), \
                mock.patch.object(model_login, "_refusal", lambda *a: None):  # it speaks https, and the service here does not
            k = Kernel(self.home)
            k.config.read_machine()
            stopped = model_login.check(k, "cursor")
        self.assertIn("no answer in 2 seconds", stopped.why)
        self.assertEqual(list((self.home / "run").glob("*")), [])


if __name__ == "__main__":
    unittest.main()
