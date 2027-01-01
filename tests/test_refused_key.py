"""A login that no longer works: SIA notices it once, starts nothing in vain with that program, says what to do, lets every other
program work on, and goes on by itself when the login works again.

The real dispatcher (`sia serve`), its supervisors and the sandbox, with a model service and an agent program on this machine
(tests/model_service.py). The service counts every question that reaches it, the refused ones too.

python3 -m unittest tests.test_refused_key -v
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import signal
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

from kernel import agents, calls, doctor, gates, kernel_checks, kernel_flow, launcher, login_check, model_login, parallel, resuming, runs, status
from kernel.config import Config
from kernel.supervisor import Kernel
from tests import at_terminal, model_service
from tests.model_service import KEY, MODEL
from tests.test_start import NAMED, SECRET, SERVICE

REPO = Path(__file__).resolve().parent.parent
REFUSED = 401, {"error": {"message": "no such key"}}
SILENT = 0, "it takes the question and says nothing"
SECOND = "stand-in-2"  # a model that the service has too
DONE = '.sia/result.json {"done": "it is there"}'  # what the model has the stand-in program write
# bin/sia and the supervisors it starts, with a service that speaks plain http and a script for an installed program.
STAND_INS = model_service.PLAIN_HTTP + """import os, sys; sys.path.insert(0, {})
from kernel import agents, launcher, login_check, resuming; launcher.unreadable_in_sandbox = lambda found: ""
if "RECHECK" in os.environ:
    login_check.RECHECK_SECONDS = agents.REFUSAL_FALLBACK_SECONDS = resuming.MOST_REST = resuming.LEAST_REST = float(os.environ["RECHECK"])
    agents.REFUSAL_WAIT = 0, 60
"""
SIA = (sys.executable, "-c", STAND_INS.format(repr(str(REPO))) + f"""
from kernel import cli, parallel
parallel.WORKER_BOOT = {STAND_INS.format("sys.argv[1]")!r} + parallel.WORKER_BOOT
sys.exit(cli.main(sys.argv[1:]))""")


class Service(model_service.Service):
    """says: what it answers now instead, as (status, body); None: as it should. does: what a Run's agent does when it is answered.
    refuses(model, question): whether it refuses the key for this one. questions: (what it said, the question)."""

    def __init__(self, test) -> None:
        self.says, self.does, self.questions, self.over = None, DONE, [], threading.Event()
        self.refuses = lambda model, question: False
        test.addCleanup(self.over.set)
        super().__init__(test)

    def answer(self, path: str, login: str, body: dict) -> tuple[int, dict | str]:
        question = body["messages"][-1]["content"]
        known = {**body, "model": MODEL} if body["model"] == SECOND else body
        status, said = self.says or (REFUSED if self.refuses(body["model"], question) else super().answer(path, login, known))
        self.questions.append((status, question))
        if status == 0:
            self.over.wait()
            return 503, "too late"
        if status == 200 and isinstance(said, dict) and question != model_login.ONE_WORD:
            said["choices"][0]["message"]["content"] = self.does if isinstance(self.does, str) else self.does(body["model"], question)
        return status, said


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a home's path may only be so long (model_login.no_room)
        self.addCleanup(tmp.cleanup)
        self.person = Path(os.path.realpath(tmp.name))
        self.home, self.key = self.person / "h", self.person / "h/kernel/credentials/a-key"
        (self.person / "tmp").mkdir()
        self.env = {"HOME": str(self.person), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8", "TMPDIR": str(self.person / "tmp")}
        self.service = Service(self)
        model_service.install(self.person)
        self.config = doctor.make_home(self.home, None, 60, None)
        self.key.parent.mkdir()
        self.key.write_text(KEY + "\n")
        self.key.chmod(0o600)
        self.write(sia_code_dir=str(REPO / "tests/fixtures/small_workflow"), cursor={
            "base_url": self.service.address, "model": MODEL, "key_file": str(self.key),
            "limits": dict.fromkeys(("per_call", "per_run", "per_day"), 10 ** 6)})

    def write(self, **values) -> None:
        self.config.write_text(json.dumps({**json.loads(self.config.read_text()), **values}))

    def two_programs(self, **behaviors) -> None:
        """One seat of Cursor and one of the fake Claude, whose Runs succeed."""
        self.write(parallel_attempts=2, agent={
            "slots": [{"implementer": p, "reviewer": p} for p in ("cursor", "fake")],
            "behaviors": {"implementer": {"result": {"done": "it is there"}}, **behaviors}})

    def sia(self, *args: str, expect: int = 0) -> str:
        p = subprocess.run([*SIA, "--home", str(self.home), *args], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, expect, p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stdout + p.stderr)
        return p.stdout

    def orders(self, *titles: str) -> None:
        body = self.person / "order.md"
        body.write_text("Acceptance: it is there.")
        for title in titles:
            self.sia("approve", re.search(r"#(\d+)", self.sia("order", "add", "--title", title, "--body-file", str(body)))[1])

    def serving(self, **env: str) -> subprocess.Popen:
        p = subprocess.Popen([*SIA, "--home", str(self.home), "serve"], env={**self.env, **env}, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)

        def end() -> None:
            if p.poll() is None:
                self.sia("stop")
            self.assertNotIn("Traceback", p.communicate(timeout=60)[0])
        self.addCleanup(p.kill)
        self.addCleanup(end)
        return p

    def wait_for(self, check, seconds: float = 60) -> None:
        end = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), end, f"waited {seconds} seconds in vain; the service said {self.said()}")
            time.sleep(0.1)

    def events(self, kind: str) -> list[dict]:
        f = self.home / "kernel/records/events.jsonl"
        return [e for e in map(json.loads, f.read_text().splitlines()) if e["event"] == kind] if f.exists() else []

    def said(self) -> list[int]:
        """What the service said to SIA's own questions."""
        return [status for status, question in self.service.questions if question == model_login.ONE_WORD]

    def starts(self) -> list[int]:
        """What it said to those of an agent program: each time a Run started one."""
        return [status for status, question in self.service.questions if question != model_login.ONE_WORD]

    def told(self, words: str) -> list[str]:
        """What SIA told the person by itself with these words in it."""
        f = self.home / "kernel/channel/decision-log.jsonl"
        told = [e["text"] for e in map(json.loads, f.read_text().splitlines()) if e["kind"] == "report"] if f.exists() else []
        return [text for text in told if words in text]

    def held(self) -> list[dict]:
        return json.loads(self.sia("status", "--json"))["held_programs"]

    def on_record(self) -> dict:
        return login_check.broken(Kernel(self.home))

    def refused(self, **env: str) -> subprocess.Popen:
        """SIA serves, and the service refused a Run's call. Then wait long enough for that Run to start a few times more."""
        self.service.says = REFUSED
        p = self.serving(**env)
        self.wait_for(lambda: self.events("attempt_paused"))
        time.sleep(4)
        return p

    def done(self, program: str = "cursor") -> int:
        """How many Runs of that program succeeded."""
        return sum(runs.is_succeeded(a) for a in Kernel(self.home).runs.all() if a.get("programs", {}).get("implementer") == program)

    def names_the_way_out(self, text: str) -> None:
        text = " ".join(text.split())
        self.assertIn("refused the key", text)
        self.assertIn("cursor-login", text)
        self.assertNotRegex(text, "[Nn]othing (waits|is waiting) for you")


class WhileSiaServes(Case):
    def test_it_is_noticed_once_and_a_new_key_carries_everything_on(self):
        self.orders("One", "Two")
        self.refused()
        self.assertEqual((len(self.starts()), len(self.said())), (1, 1), "the Run's call, and SIA's own question")
        told, = self.told("SIA paused new work for Cursor")
        self.assertIn("every five minutes at first and at least once an hour", told)
        for text in (told, self.sia("status"), self.sia("inbox")):
            self.names_the_way_out(text)
        self.assertEqual(self.told("The queue is empty"), [], "an approved Order waits")
        self.service.says = None
        code, out = at_terminal.run([*SIA, "--home", str(self.home), "cursor-login"], [(SERVICE, ""), (SECRET, KEY), (NAMED, "")],
                                    self.env, self.person)
        self.assertEqual(code, 0, out)
        self.wait_for(lambda: self.done() == 2, 40)  # and not after RECHECK_SECONDS
        self.assertEqual([len(self.events(kind)) for kind in ("dispatch_paused", "dispatch_resumed", "attempt_started")], [1, 1, 2])
        self.assertEqual((len(self.told("SIA paused")), len(self.told("Cursor reopened"))), (1, 1))
        self.assertNotIn("cursor-login", self.sia("status") + self.sia("inbox"))
        self.wait_for(lambda: self.told("The queue is empty"))

    def test_a_key_file_corrected_by_hand_counts_at_once(self):
        self.key.write_text("another-key-that-is-not-known\n")
        self.orders("One")
        self.serving()
        self.wait_for(lambda: self.said() == [401])
        time.sleep(2)
        self.key.write_text(KEY + "\n")
        self.wait_for(lambda: self.done() == 1, 40)
        self.assertEqual(self.said(), [401, 200])

    def test_what_a_person_reads_is_true_now(self):
        self.orders("One", "Two")
        self.refused(RECHECK="1")
        self.service.says = 503, "in repair"
        self.wait_for(lambda: self.said()[-2:] == [503, 503])
        self.assertEqual(len(self.starts()), 1, "nobody knows yet that the key works")
        page = " ".join(self.sia("inbox").split())
        self.assertIn("refused the key (HTTP 401)", page)
        self.assertIn("HTTP 503", page)
        cursor = json.loads(self.config.read_text())["cursor"]
        self.service.says = None
        self.write(cursor={**cursor, "model": "one-that-is-not-there"})
        self.wait_for(lambda: self.starts()[1:] == [404])  # the key is taken, and what is wrong now is said by the Run
        self.wait_for(lambda: "one-that-is-not-there" in self.sia("status"))
        self.assertNotIn("refused", self.sia("status") + self.sia("inbox"))
        self.assertEqual(self.on_record(), {})

    def test_an_answered_question_starts_nothing_in_vain(self):
        self.service.does = ".sia/question.md Which colour?"
        self.orders("One")
        self.serving()
        self.wait_for(lambda: "Which colour?" in self.sia("inbox"))
        self.service.says, self.service.does = REFUSED, DONE
        self.orders("Two")
        self.wait_for(lambda: self.on_record() and self.said())
        self.assertEqual(self.starts(), [200, 401])
        self.sia("answer", "1", "blue")
        self.wait_for(lambda: len(self.events("attempt_paused")) == 3)
        self.assertEqual((self.starts(), self.said()), ([200, 401], [401, 401]), "the Run asked for itself, and started no program")
        self.names_the_way_out(Kernel(self.home).runs.get("a-0001")["reason"])
        self.service.says = None
        self.key.touch()
        self.wait_for(lambda: self.done() == 2, 40)
        self.goes_on_in_the_session_that_asked()

    def test_an_answer_whose_call_is_refused_goes_to_the_same_session_later(self):
        self.service.does = ".sia/question.md Which colour?"
        self.orders("One")
        self.serving()
        self.wait_for(lambda: "Which colour?" in self.sia("inbox"))
        self.service.says, self.service.does = REFUSED, DONE
        self.sia("answer", "1", "blue")
        self.wait_for(lambda: self.on_record() and self.said())
        self.service.says = None
        self.key.touch()
        self.wait_for(lambda: self.done() == 1, 40)
        self.goes_on_in_the_session_that_asked()

    def test_an_answer_whose_call_broke_off_goes_to_a_new_session(self):
        """Something in the old one may be what breaks."""
        self.service.does = ".sia/question.md Which colour?"
        self.orders("One")
        self.serving()
        self.wait_for(lambda: "Which colour?" in self.sia("inbox"))
        self.service.does, as_ever = DONE, self.service.answer
        breaks = iter([(400, {"error": {"message": "this conversation is broken"}})])
        self.service.answer = lambda *args: next(breaks, None) or as_ever(*args)
        self.sia("answer", "1", "blue")
        self.wait_for(lambda: self.done() == 1, 40)
        asked, = [e["session"] for e in self.events("question_answered")]
        self.assertEqual([e["resume"] for e in self.events("call_started")], [None, asked, None])
        last = self.service.questions[-1][1]
        for part in ("Order #1: One", "Acceptance: it is there.", "Which colour?", "blue"):
            self.assertIn(part, last, "the new session gets the task, the question and the answer")
        self.assertEqual(len(self.events("question_asked")), 1)

    def goes_on_in_the_session_that_asked(self) -> None:
        asked, = {e["session"] for e in self.events("question_answered")}
        first, *later = [e["resume"] for e in self.events("call_started") if e["attempt"] == "a-0001"]
        self.assertEqual((first, set(later)), (None, {asked}))
        self.assertTrue([1 for status, question in self.service.questions if status == 200 and "answer: blue" in question])


class ANight(Case):
    """A login that does not work and nobody there: many rounds of the real dispatcher, with a second for the five minutes between two
    looks. What the person was told, how often a program started in vain, and what the pages said meanwhile."""

    def night(self) -> list[str]:
        """What `sia status`, its --json and `sia inbox` said, where they did not name the login."""
        self.orders("One")
        self.serving(RECHECK="1")
        self.wait_for(lambda: self.on_record())
        silent, end = [], time.monotonic() + 12
        while time.monotonic() < end:
            pages = [self.sia("status"), self.sia("inbox"), json.dumps(self.held())]
            silent += [page for page in pages if "does not work" not in " ".join(page.split())]
            time.sleep(0.3)
        self.assertEqual((self.messages(), len(self.told("SIA can start no new work now"))), ((1, 0), 1))
        return silent

    def messages(self) -> tuple[int, int]:
        """How often the person was told that it does not work, and that it works again."""
        return len(self.told("SIA paused new work")), len(self.told("reopened"))

    def morning(self) -> None:
        """It works again, and nobody did anything here."""
        self.wait_for(lambda: self.told("reopened"), 40)
        self.wait_for(lambda: any(map(runs.is_succeeded, Kernel(self.home).runs.all())))
        self.assertEqual((self.messages(), self.on_record(), self.held()), ((1, 1), {}, []))
        self.assertNotIn("does not work", self.sia("status") + self.sia("inbox"))

    def test_a_key_that_is_refused_for_the_model_of_the_second_role(self):
        self.write(cursor={**json.loads(self.config.read_text())["cursor"], "models": {"reviewer": SECOND}})
        self.service.does = lambda model, question: (
            '.sia/result.json {"verdict": "pass", "report": "good"}' if model == SECOND else DONE if "The reviewer passed" in question else
            '.sia/result.json {"handoff": "review"}')
        self.service.refuses = lambda model, question: model == SECOND
        self.assertEqual(self.night(), [])
        self.assertEqual(self.starts(), [200, 401], "no program started after the first refusal")
        self.assertGreater(len(self.said()), 5)
        self.assertEqual(set(self.said()), {401}, "SIA asks the model that was refused")
        self.service.refuses = lambda model, question: False
        self.service.does = '.sia/result.json {"verdict": "pass", "report": "good"}'
        self.wait_for(lambda: len(self.starts()) > 2)
        self.service.does = DONE
        self.morning()

    def test_a_program_whose_look_passes_and_whose_calls_are_refused(self):
        self.write(agent={"adapter": "fake", "behaviors": {"implementer": {"login_error": True}}})
        self.assertEqual(self.night(), [])
        self.assertLessEqual(len(self.events("login_broken")), 4, "each rest is twice the one before: 1, 2, 4 and 8 seconds")
        self.write(agent={"adapter": "fake", "behaviors": {"implementer": {"result": {"done": "it is there"}}}})
        self.morning()

    def test_a_model_that_answers_the_look_and_refuses_the_work(self):
        self.service.refuses = lambda model, question: question != model_login.ONE_WORD
        silent = self.night()
        self.assertLessEqual(len(silent), 12, "only while the first call after the answer is under way")
        self.assertLessEqual(len(self.starts()), 5)
        self.service.refuses = lambda model, question: False
        self.morning()


class NotTheWork(Case):
    """A model service that has nothing for anybody while a Run works, and nobody there. No Run is lost for it and none waits for a person:
    all goes on by itself once the service answers again, however long that took. The person hears of it once."""

    def away(self, says, stop_kind: str, *orders: str, seconds: float = 8, tried=lambda: True) -> None:
        """The service says the same for so many seconds, and until `tried`: a busy machine needs longer for as many tries."""
        orders = orders or ("One",)
        self.write(self_resume={"backoff_seconds": 0.1})
        self.service.says = says
        self.orders(*orders)
        self.serving(RECHECK="1")
        self.wait_for(lambda: self.events("attempt_paused") or self.events("attempt_ended"))
        began = time.monotonic()
        time.sleep(seconds)
        self.wait_for(tried)
        self.assertEqual({e["stop_kind"] for e in self.events("attempt_paused")}, {stop_kind})
        self.assertLessEqual(len(self.starts()), (time.monotonic() - began + 6) * len(orders), "a rest between two tries")
        self.service.says, self.service.refuses = None, lambda model, question: False
        self.wait_for(lambda: len(self.events("attempt_ended")) == len(orders), 30)
        self.assertEqual((self.done(), self.events("self_resume_gave_up")), (len(orders), []))

    def test_a_credit_that_is_used_up(self):
        # Here a credit counts as used up for a second only: a busy dispatcher can look too late, and hears of it at the next refusal
        self.away((402, {"error": {"message": "Insufficient Balance"}}), "plan",
                  tried=lambda: len(self.events("attempt_paused")) > 3 and self.told("SIA paused new work"))
        self.wait_for(lambda: self.told("reopened"))
        told, = self.told("SIA paused new work")
        self.assertRegex(told, "HTTP 402: .*somebody has to add some. .* It is asked again at about ")
        self.assertEqual((len(self.told("reopened")), len(self.events("dispatch_resumed"))), (1, 1))

    def test_a_credit_that_covers_one_word_and_not_the_work(self):
        answer, spent = self.service.answer, (403, {"error": {"message": "the balance does not cover it", "code": "insufficient_user_quota"}})
        self.service.answer = lambda path, login, body: spent if self.service.says and body["messages"][-1]["content"] != model_login.ONE_WORD else (
            answer(path, login, body))
        self.away((200, "ok"), "plan")

    def test_an_account_that_the_service_closed_for_now(self):
        self.away((400, {"error": {"message": "make sure your account is in good standing", "code": "Arrearage"}}), "login")
        told, = self.told("SIA paused new work")
        self.assertIn("Not even one word goes through at its model service: HTTP 400. It may be the account there", told)
        self.wait_for(lambda: self.told("reopened"))

    def test_a_page_in_the_place_of_every_answer(self):
        self.away((200, "<html>We are back soon</html>"), "login")
        told, = self.told("SIA paused new work")
        self.assertRegex(told, "HTTP 200 and a reply that is not one whole answer. It may be the account there, or the address")
        self.wait_for(lambda: self.told("reopened"))

    def test_a_service_that_is_out_of_order_for_longer_than_three_tries(self):
        self.away((503, "in repair"), "model", "One", "Two", tried=lambda: len(self.events("self_resumed")) > 6)
        told, = self.told("got no answer from its model service again")
        self.assertRegex(told, "after 3 more tries. SIA goes on trying by itself.* HTTP 503 .* check cursor.base_url")
        self.assertLessEqual(len(self.told("The queue is empty")), 2, "at the start and at the end, and not after each try")

    def test_an_order_that_breaks_the_service_each_time_is_told_once_and_holds_no_other_up(self):
        answer = self.service.answer
        self.service.answer = lambda path, login, body: (500, "a fault of its own") if "Order #1" in json.dumps(body) else answer(path, login, body)
        self.write(self_resume={"backoff_seconds": 0.1}, parallel_attempts=2)
        self.orders("One", "Two")
        self.serving(RECHECK="1")
        self.wait_for(lambda: self.done() == 1 and len(self.events("self_resumed")) > 6)
        told, = self.told("got no answer from its model service again")
        self.assertIn("If this Run alone has the trouble, `sia abandon 1` ends it between two tries", told)

    def test_a_model_that_the_service_does_not_have_for_a_while(self):
        self.away((503, {"error": {"message": "No available channel", "code": "model_not_found"}}), "model_gone",
                  tried=lambda: len(self.events("self_resumed")) > 3)
        told, = self.told("SIA paused new work")
        self.assertIn("name a model the endpoint offers", told)
        self.assertEqual(self.told("got no answer from its model service"), [], "it did answer")
        self.wait_for(lambda: self.told("reopened"))


class OneOfTwoPrograms(Case):
    def setUp(self) -> None:
        super().setUp()
        self.two_programs()

    def test_only_the_seat_of_the_refused_key_is_held(self):
        self.orders("One", "Two", "Three", "Four")
        self.refused()
        self.wait_for(lambda: self.done("fake") == 3)
        self.assertEqual((len(self.starts()), self.done()), (1, 0))
        self.assertEqual([(e["program"], e["gate"]) for e in self.events("dispatch_paused")], [("cursor", "login")])
        held, = self.held()
        self.assertIn("The login of Cursor does not work", held.pop("why"))
        self.assertEqual(held, {"name": "cursor", "label": "Cursor", "kind": "login", "until": None, "settled_by": "sia cursor-login"})
        self.service.says = None
        self.key.touch()
        self.wait_for(lambda: self.done() == 1, 40)
        self.assertEqual(self.held(), [])

    def test_a_sign_in_that_ended_holds_only_its_program_too_and_each_is_named_once(self):
        self.two_programs(login_check="fail")
        self.orders("One", "Two")
        serving = self.serving()
        self.wait_for(lambda: self.done() == 2)
        self.assertIsNone(serving.poll())
        self.assertEqual(list(self.on_record()), ["fake"])
        self.orders("Three")
        self.service.says = REFUSED
        self.wait_for(lambda: len(self.on_record()) == 2)
        for page in (self.sia("status"), self.sia("inbox")):
            self.assertEqual([len(re.findall(f"login of {name}", page)) for name in ("Cursor", "fake Claude")], [1, 1], page)
            self.assertIn("sia cursor-login", page)
            self.assertIn("sia claude-login", page)

    def test_a_run_goes_on_when_its_own_program_can_log_in_again(self):
        self.two_programs(implementer={"login_error": True})
        self.orders("One", "Two")
        self.service.says = REFUSED
        self.serving()
        self.wait_for(lambda: len(self.on_record()) == 2 and len(self.events("attempt_paused")) >= 2)
        self.two_programs(login_check="fail")
        self.service.says = None
        self.wait_for(lambda: self.done() == 1, 40)
        time.sleep(1)
        self.assertEqual((self.done("fake"), list(self.on_record())), (0, ["fake"]))

    def test_a_service_that_takes_the_question_and_says_nothing_holds_nobody_up(self):
        self.orders("One", "Two")
        for i, ends in enumerate((lambda p: self.sia("stop"), lambda p: p.send_signal(signal.SIGINT))):
            with self.subTest(end=i):
                self.service.says = REFUSED
                p = self.serving(RECHECK="1")
                self.wait_for(lambda: self.on_record() and self.done("fake") == i + 1)
                self.service.says = SILENT
                self.wait_for(lambda: self.said()[-1:] == [0])
                self.orders(f"More {i}")
                self.wait_for(lambda: self.done("fake") == i + 2, 20)
                asked, began = len(self.said()), time.monotonic()
                ends(p)
                p.wait(30)
                self.assertLess(time.monotonic() - began, 8)
                self.assertEqual(len(self.said()), asked, "one question at a time")
                self.assertEqual(list((self.person / "tmp").glob("sia-model-*")), [], "the question ended before SIA did")


class StoppedAndStartedAgain(Case):
    def setUp(self) -> None:
        super().setUp()
        self.orders("One", "Two")
        self.first = self.refused()
        self.sia("stop")
        self.first.wait(60)
        self.asked = len(self.said())

    def test_it_stays_up_and_looks_at_once(self):
        again = self.serving()
        self.wait_for(lambda: len(self.said()) == self.asked + 1, 20)
        time.sleep(2)
        self.assertIsNone(again.poll())
        self.assertEqual((len(self.starts()), len(self.said()), len(self.told("SIA paused"))), (1, self.asked + 1, 1))
        self.sia("stop")
        again.wait(60)
        self.assertIn("cursor-login", self.sia("status"))
        self.service.says = None
        self.serving()
        self.wait_for(lambda: self.done() == 2, 40)

    def test_every_command_that_cannot_work_names_the_way_out(self):
        for i, (command, code) in enumerate(((["serve", "--until-idle"], 3), (["run", "Something else"], 2), (["resume"], 3))):
            said = self.sia(*command, expect=code)
            self.names_the_way_out(said)
            self.assertIn("if SIA is not running", " ".join(said.split()), "each of these has ended, and looks at nothing any more")
            self.assertEqual(said.count("SIA first looks whether the login of Cursor works. This can take up to 90 seconds.\n"), 1, said)
            if i == 0:
                self.assertEqual(len(self.said()), self.asked + 1)
        self.assertEqual((len(self.starts()), len(self.events("attempt_started"))), (1, 1))

    def test_a_resume_by_hand_goes_on_as_soon_as_the_key_works(self):
        self.service.says = None
        self.sia("resume")
        self.assertEqual((self.done(), self.on_record()), (1, {}))
        self.assertNotIn("refused the key", self.sia("status"))

    def test_after_a_new_key_nothing_is_said_of_the_old_one_also_before_sia_starts(self):
        self.service.says = None
        code, out = at_terminal.run([*SIA, "--home", str(self.home), "cursor-login"], [(SERVICE, ""), (SECRET, KEY), (NAMED, "")],
                                    self.env, self.person)
        self.assertEqual((code, self.on_record()), (0, {}), out)

    def test_so_does_a_new_run_by_hand(self):
        self.service.says = None
        self.sia("run", "Something else")
        self.assertEqual((self.done(), self.on_record()), (1, {}))


class WhatIsAsked(Case):
    """One look at a login (Kernel.login_works), and when it is due."""

    def setUp(self) -> None:
        super().setUp()
        self.k = Kernel(self.home)
        for name, stand_in in (("kernel.login_check.KEY_SECONDS", 1), (
                "http.client.HTTPSConnection", lambda host, port, timeout, context: HTTPConnection(host, port, timeout=timeout))):
            patch = mock.patch(name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)

    def look(self, program: str = "cursor") -> bool:
        return self.k.login_works(self.team().adapters[program])

    def team(self) -> agents.Team:
        return agents.from_config(self.k.config.checked().agent)

    def mark(self, program: str = "cursor") -> None:
        login_check.mark_broken(self.k, program, {"id": "a-0001"}, "The model service refused the key (HTTP 401)")

    def test_nothing_as_long_as_no_call_was_refused(self):
        self.assertEqual(login_check.due(self.k, self.team()), [])
        self.mark()
        self.assertEqual(login_check.due(self.k, self.team()), ["cursor"])

    def test_again_after_five_minutes_and_at_once_when_the_key_or_the_config_was_written(self):
        self.mark()
        self.service.says = REFUSED
        for write, due in ((lambda: None, []), (lambda: self.key.write_text("another-key-of-this-service\n"), ["cursor"]),
                           (lambda: self.write(call_timeout_seconds=99), ["cursor"])):
            self.look()
            write()
            self.assertEqual(login_check.due(self.k, self.team()), due)
        self.look()
        with mock.patch.object(time, "time", return_value=time.time() + 301):
            self.assertEqual(login_check.due(self.k, self.team()), ["cursor"])

    def test_a_new_key_that_works_is_told_at_once_and_an_old_one_that_works_again_with_the_first_call(self):
        for write, told in ((lambda: None, []), (lambda: self.key.write_text(KEY), ["cursor"])):
            login_check.forget(self.k, ["cursor"])
            gates.announce(self.k, {})
            self.mark()
            gates.announce(self.k, gates.logins(self.k))
            self.service.says = REFUSED
            self.look()
            self.service.says = None
            write()
            self.assertTrue(self.look())
            self.assertEqual((self.on_record(), gates.announce(self.k, {})), ({}, ([], told)))

    def test_a_question_that_a_stop_cut_short_says_nothing(self):
        self.mark()
        before = self.on_record()
        self.service.says = SILENT
        with mock.patch.object(Kernel, "stop_requested", return_value=True):
            self.assertFalse(self.look())
        self.assertEqual(self.on_record(), before)

    def test_sia_does_not_end_before_a_look_that_is_under_way(self):
        """What the look started, a program in the sandbox perhaps, would be left behind."""
        over = threading.Event()
        self.addCleanup(over.set)
        look = threading.Thread(target=over.wait)
        look.start()
        pool = mock.Mock(k=self.k, desk=None, workers={}, adopted={}, looks={"cursor": look})
        self.assertTrue(parallel.Pool.wind_down(pool))
        over.set()
        look.join()
        self.assertFalse(parallel.Pool.wind_down(pool))

    def test_the_idle_report_is_told_again_once_another_run_is_over(self):
        self.mark()
        held = gates.paused(self.k, self.k.config.checked(), None)
        for closed, keeps, says in ((held, (3, "why"), "SIA can start no new work"), ({}, None, "The queue is empty")):
            pool = mock.Mock(k=self.k, closed=closed, said_idle=(), **{"kept_from.return_value": keeps})
            waits, over = (self.k.runs.create(f"Order {n}", item={"number": n, "source": ""}) for n in (1, 2))
            self.k.runs.end_segment(waits, runs.Paused.for_login("cursor", "its key was refused") if closed else runs.Paused.for_model("HTTP 503"))
            with self.subTest(says):
                parallel.Pool.say_idle(pool, [waits["id"]])
                parallel.Pool.say_idle(pool, [waits["id"]])
                self.assertIn(says, *(call.args[0] for call in pool.dm.report.call_args_list))
                self.k.runs.end_segment(over, runs.Finished.succeeded("it is there"))
                parallel.Pool.say_idle(pool, [waits["id"], over["id"]])
                self.assertEqual(pool.dm.report.call_count, 2)
                self.assertIn("Done since the last idle: #2", pool.dm.report.call_args.args[0])

    def test_a_core_review_waits_for_the_login_of_the_program_that_does_it(self):
        self.two_programs()
        self.mark()
        self.service.says = REFUSED
        a = self.core_review()
        self.assertEqual((a["stop_kind"], self.starts()), ("login", []))
        pool = mock.Mock(k=self.k, no_start="")
        self.assertFalse(parallel.Pool.wait_is_over(pool, a), "its own programs can log in, the one that reviews cannot")
        login_check.forget(self.k, ["cursor"])
        self.assertTrue(parallel.Pool.wait_is_over(pool, a))

    def test_a_core_review_that_its_model_never_answered_costs_the_run_none_of_its_time(self):
        self.two_programs()

        def asks(*args):
            time.sleep(0.2)
            return "error", agents.CallOutcome(False, None, "in repair", stop=agents.Unavailable(), tokens={"input": 9, "output": said}), None
        for said, counts in ((0, False), (1, True)):
            with self.subTest(said=said), mock.patch.object(agents.CursorAdapter, "unready", return_value=None):  # also where Cursor is not installed
                a = self.core_review(_ask_reviewer=asks, _pinned_in_box=mock.Mock(return_value=("", "", "finished")))
                self.assertEqual((a["stop_kind"], a["active_seconds"] > 0), ("model", counts))

    def core_review(self, **stand_ins) -> dict:
        """A Run once its core review by Cursor stopped."""
        a = self.k.runs.create("One")
        a.update(programs={"implementer": "fake", "reviewer": "fake"}, kernel_line={"fingerprint": "f" * 64},
                 workspace=str(self.person / a["id"] / "impl"))
        with mock.patch.multiple(kernel_flow, _bound=mock.DEFAULT, _other_family=mock.Mock(return_value=("cursor", "")), **stand_ins), \
                mock.patch.multiple(kernel_flow.kernel_approval, core_review_for=mock.Mock(return_value=None), core_reviews_today=lambda *a, **kw: 0):
            out = kernel_flow._core_review(self.k, a, self.k.config.checked(), mock.Mock(per_day=9), REPO, REPO, "f" * 64, ["kernel/runs.py"],
                                           kernel_checks.begin(a, "core_review"))
        self.k.runs.end_segment(a, out.ending)
        return a

    def test_it_works_again_unless_one_word_is_refused_or_gets_no_answer(self):
        no_credit, no_model = ({"error": {"code": code, "message": "no"}} for code in ("insufficient_user_quota", "model_not_found"))
        for says, held, words in ((REFUSED, True, ["(HTTP 401)"]), ((403, "no"), True, ["refused the key (HTTP 403)"]),
                                  ((503, "in repair"), True, ["(HTTP 401)", "(HTTP 503)"]), (SILENT, True, ["(HTTP 401)", "did not answer within"]),
                                  ((404, "no such page"), True, ["(HTTP 404)"]), ((400, "closed for now"), True, ["turned the request down (HTTP 400)"]),
                                  ((404, no_model), False, []), ((503, no_model), False, []), ((402, "top up first"), False, []), ((403, no_credit), False, []),
                                  ((429, "slow down"), False, []), ((200, "<html>welcome</html>"), True, ["not that model (HTTP 200)"]),
                                  ((200, {"error": {"message": "busy"}}), True, ["not that model (HTTP 200)"]), (None, False, [])):
            with self.subTest(says=says):
                login_check.forget(self.k, ["cursor"])
                self.mark()
                self.service.says, began = says, time.monotonic()
                self.assertEqual((self.look(), list(self.on_record())), (not held, ["cursor"] if held else []))
                self.assertLess(time.monotonic() - began, 30, "KEY_SECONDS is one second here")
                self.assertEqual("cursor" in gates.logins(self.k), held)
                for part in words:
                    self.assertIn(part, gates.logins(self.k)["cursor"].why)

    def test_a_second_refusal_takes_the_place_of_what_came_since_the_first(self):
        for refused in ((403, "no"), (400, "closed for now")):
            with self.subTest(refused):
                login_check.forget(self.k, ["cursor"])
                self.mark()
                for self.service.says in ((503, "in repair"), refused):
                    self.look()
                self.assertNotRegex(gates.logins(self.k)["cursor"].why, "HTTP 401|HTTP 503")

    def test_the_triage_agent_is_not_started_either(self):
        self.mark()
        self.service.says = REFUSED
        a = {"id": "a-0001", "programs": {"implementer": "fake", "reviewer": "cursor"}, "workspace": str(self.person / "a-0001"), "spent_usd": "0"}
        rules = self.person / "rules.md"
        rules.write_text("Decide by these.")
        self.write(decision_maker={"kind": "cli", "role": str(rules), "policy": str(rules)})
        with mock.patch.object(calls, "call") as call, mock.patch.object(launcher, "HOME", self.person), \
                mock.patch.object(launcher, "unreadable_in_sandbox", return_value=""):  # the stand-in, also where Cursor is not installed
            answer, _, why = calls.run_triage(self.k, a, "question", "Which colour?")
        self.assertEqual((answer, call.call_count), (None, 0))
        self.assertIn("the login of Cursor, which should give it, does not work", why)

    def test_a_program_that_no_seat_names_any_more_is_forgotten(self):
        self.mark("opencode")
        self.mark()
        login_check.due(self.k, self.team())
        self.assertEqual(list(self.on_record()), ["cursor"])

    def test_opencode_is_asked_about_as_doctor_does(self):
        opencode = {"binary": "/b", "provider": "gw", **json.loads(self.config.read_text())["cursor"]}
        for api in ("chat", "responses"):  # the second is one that SIA's own question does not use
            with self.subTest(api=api), mock.patch.object(model_login, "_own_word") as program_asks:
                self.write(agent={"slots": [{"implementer": "opencode", "reviewer": "opencode"}]}, opencode={**opencode, "api": api})
                self.mark("opencode")
                self.service.questions.clear()
                for self.service.says, program_asks.return_value in ((REFUSED, agents.Unready("The model service refused the key (HTTP 401)")),
                                                                     ((503, "no"), agents.Unready("it did not answer in time"))):
                    self.assertFalse(self.look("opencode"))
                self.assertIn("(HTTP 401)", gates.logins(self.k)["opencode"].why)
                self.service.says = program_asks.return_value = None
                self.assertTrue(self.look("opencode"))
                self.assertEqual((self.said(), program_asks.call_count), (([401, 503, 200], 0) if api == "chat" else ([], 3)))
                self.assertLessEqual({asked.args[-1] for asked in program_asks.call_args_list}, {login_check.KEY_SECONDS})


class WhatThePersonHears(Case):
    """Of a model service that is not there, or takes no request, while SIA goes on trying."""

    def setUp(self) -> None:
        super().setUp()
        self.k, self.dm = Kernel(self.home), mock.Mock()

    def waits(self, title: str, program: str = "cursor", tries: int = 3) -> dict:
        """A Run that its model service stopped, after so many tries of SIA's own."""
        a = self.k.runs.create(title)
        call = {"role": "implementer", "program": program, "outcome": "error", "seconds": 1, "cost_usd": "0"}
        a.update(programs={"implementer": program, "reviewer": program}, calls=[call] * (tries + 1),
                 self_resumed=[{"at": 0, "cause": "model", "calls": n + 1} for n in range(tries)])
        self.k.runs.end_segment(a, runs.Paused.for_model("HTTP 503"))
        return a

    def hears(self) -> list[str]:
        """What one look of the dispatcher tells them."""
        resumer = resuming.Resumer(self.k)
        for a, v in resumer.verdicts(self.k.runs.current(), (), True, {}):
            if v.news:
                resumer.hand_over(a, v, self.dm)
        said = [call.args[0] for call in self.dm.report.call_args_list]
        self.dm.report.reset_mock()
        return said

    def test_that_it_gives_no_answer_once_a_day_and_for_each_program(self):
        self.waits("One", tries=2)
        self.assertEqual(self.hears(), [])
        two = self.waits("Two")
        self.waits("Three")
        looks = int(time.time()) + 0.0006  # to three places that is later than now
        with mock.patch.object(gates, "time", SimpleNamespace(time=lambda: looks)):
            first, = self.hears()
        self.assertIn("Run 2 got no answer from its model service again, after 3 more tries", first)
        self.waits("Four", "fake")
        self.assertRegex("".join(self.hears()), "^Run 4 got no answer")
        self.k.runs.end_segment(two, runs.Paused.limit_reached("its time is over"))  # it tries no more, and a service can go away again
        self.assertRegex("".join(self.hears()), "^Run 2 reached a limit")
        real = time.time
        for hours, heard in ((1, 0), (23, 0), (25, 2), (26, 0), (-1, 2)):  # the last: the clock was set back
            with self.subTest(hours=hours), mock.patch.object(gates, "time", SimpleNamespace(time=lambda: real() + hours * 3600)):
                self.assertEqual(len(self.hears()), heard)

    def test_of_a_service_that_went_away_in_the_middle_of_the_work_too(self):
        a = self.waits("One", tries=0)
        a["calls"].insert(0, {**a["calls"][0], "outcome": "ok"})
        self.k.runs.save(a)
        for tries in range(3):
            self.assertEqual(self.hears(), [], tries)
            resuming.Resumer(self.k).note("a-0001", resuming.Verdict("now", "model", "it is asked again"))
            a = self.k.runs.get("a-0001")
            self.k.runs.save({**a, "calls": [*a["calls"], a["calls"][-1]]})
        first, = self.hears()
        self.assertIn("after 3 more tries", first)

    def test_of_a_run_at_its_limit_each_time_that_it_gets_there(self):
        """Live a-0893: it used up its four hours, and nobody knew that it waited for them."""
        limit = runs.Paused.limit_reached("This Run reached its time limit (4 hours).")
        for title, kind in (("One", ""), ("Another round", gates.PICKING)):  # picking ends that one itself
            self.k.runs.end_segment({**self.k.runs.create(title), "kind": kind}, limit)
        for _ in range(2):
            self.assertEqual((self.hears(), self.hears()), ([
                "Run 1 reached a limit and waits for you. Raise that limit first, then run `sia resume 1` to carry on, "
                "or `sia abandon 1` to abandon it. Reason: This Run reached its time limit (4 hours)."], []))
            self.k.runs.resumed(a := self.k.runs.get("a-0001"))
            self.k.runs.end_segment(a, limit)
        self.assertEqual(self.events("self_resume_gave_up"), [])
        self.assertEqual(len(self.hears()), 1)
        a = {**self.k.runs.get("a-0001"), "self_resumed": [{"at": 0, "cause": "crash", "calls": 0}] * 3}
        self.k.runs.end_segment(a, runs.Paused.crashed("its supervisor could not start"))  # they had it go on, and it never ran
        self.assertRegex("".join(self.hears() + self.hears()), "^Run 1 stopped again [^.]*. The Kernel has resumed it 3 times[^:]*: its supervisor could not start$")

    def test_of_a_change_to_a_kernel_that_the_guard_took_out_of_use(self):
        """Every other Run goes on, whichever Kernel had begun it."""
        for title, more in (("One", {"kernel_line": {"base": "k2"}}), ("Two", {"kernel_line": {"base": "k1"}}), ("Three", {"kernel": "k2"})):
            self.k.runs.end_segment({**self.k.runs.create(title), **more}, runs.Paused.crashed("its supervisor is gone"))
        stands = lambda: [(v.when, v.cause) for _, v in resuming.Resumer(self.k).verdicts(self.k.runs.current(), (), True, {})]
        in_use = lambda kernel: self.k.record.event("kernel_switched", None, kernel=kernel)
        back_from = lambda kernel: self.k.record.event("guard_rolled_back", None, kernel="k1", previous=kernel)
        in_use("k2")
        back_from("k2")
        self.assertEqual(stands(), [("person", "kernel"), ("now", "crash"), ("now", "crash")])
        self.assertEqual((self.hears(), self.hears()), ([
            "Run 1 changes a Kernel that the guard took out of use, so its change could not be put in. Run `sia abandon 1` to give it up, and "
            "approve its Order again to have it done with the Kernel in use. Reason: its supervisor is gone"], []))
        self.assertEqual([(e["attempt"], e["cause"]) for e in self.events("self_resume_gave_up")], [("a-0001", "kernel")])
        in_use("k3")
        back_from("k3")
        self.assertEqual(stands()[0], ("person", "kernel"), "the guard went back once more, from another one")
        for kernel in ("k2", "k4"):  # a person put it in use again, and later another one
            in_use(kernel)
            self.assertEqual(stands(), [("now", "crash")] * 3)

    def test_what_they_did_to_a_run_meanwhile_stands_and_the_record_tells_of_it_too(self):
        self.waits("One")
        self.dm.report.side_effect = OSError("no room left")
        resumer = resuming.Resumer(self.k)
        (a, v), = resumer.verdicts(self.k.runs.current(), (), True, {})
        self.k.abandon(1)
        resumer.hand_over(a, v, self.dm)
        self.assertTrue(runs.is_abandoned(self.k.runs.get("a-0001")))
        self.assertEqual([(e["program"], e["count"]) for e in self.events("self_resume_unanswered")], [("cursor", 3)])

    def announced(self) -> tuple[list[str], list[str]]:
        new, reopened = gates.announce(self.k, gates.paused(self.k, self.k.config.checked(), None))
        return [g.kind for g in new], reopened

    def refused(self, until: float) -> None:
        gates.mark_exhausted(self.k, "cursor", {"id": "a-0001"}, "HTTP 402", until)

    def test_of_two_troubles_that_take_turns_each_once(self):
        for n in range(5):
            self.waits(f"Order {n}")
        self.assertEqual(self.announced(), (["failures"], []))
        for heard in (["quota"], [], []):
            self.refused(time.time() + 600)
            self.assertEqual(self.announced(), (heard, []))
            self.refused(0)  # its time is over
            self.assertEqual(self.announced(), ([], []), "and the other one holds the program again")
        gates.call_ended(self.k, "cursor", "ok", agents.CallOutcome(True, None, "done"), 5)
        self.assertEqual(self.announced(), ([], []), "a call went through, and no Run was done yet")
        self.refused(time.time() + 600)
        self.assertEqual(self.announced(), (["quota"], []), "that is a new one")
        self.refused(0)
        gates.call_ended(self.k, "cursor", "ok", agents.CallOutcome(True, None, "done"), 5)
        self.k.record.event("dispatch_unpaused", None, program="cursor")
        self.assertEqual((self.announced(), self.announced()), (([], ["cursor"]), ([], [])))
        for n in range(5):
            self.waits(f"Order {n} later")
        self.assertEqual(self.announced(), (["failures"], []))
        self.k.record.event("dispatch_unpaused", None, program="cursor")
        self.refused(time.time() + 600)
        self.assertEqual(self.announced(), (["quota"], []), "one is over and the other holds the program, so it takes no work yet")

    def test_of_a_plan_that_is_used_up_anew_after_one_long_call(self):
        """SIA works again from its reset on, and the first call since then ends at the next limit."""
        for tokens, heard in ((None, ["quota"]), (None, []), ({"output": 0}, []), ({"output": 80_000}, ["quota"]), ({"output": 0}, [])):
            gates.call_ended(self.k, "cursor", "quota", agents.CallOutcome(False, None, "used up", tokens=tokens), 5)
            self.refused(time.time() + 600)
            with self.subTest(tokens):
                self.assertEqual(self.announced(), (heard, []))
            self.refused(0)  # its time is over
            self.assertEqual(self.announced(), ([], []), "nobody knows yet whether it is there again")

    def test_a_used_up_quota_is_there_again_after_a_call_of_any_kind_that_ended_well(self):
        self.assertEqual({f.name for f in (REPO / "kernel").glob("*.py") if "login_check.went_through(" in f.read_text()}, {"gates.py"})
        well = agents.CallOutcome(True, None, "done")
        for ending, until, there in (("ok", 0, True), ("error", 0, False), ("ok", time.time() + 600, False)):
            with self.subTest(ending, until=until):
                self.refused(until)
                gates.call_ended(self.k, "cursor", ending, well if ending == "ok" else agents.CallOutcome(False, None, "broke"), 5)
                self.assertEqual("cursor" not in gates._quota_marks(self.k), there)
        later = {"cursor": {"until": time.time() + 600}}
        with mock.patch.object(gates, "_quota_marks", side_effect=[{"cursor": {"until": 0}}, later]):  # another call is refused just then
            gates.call_ended(self.k, "cursor", "ok", well, 5)
        self.assertEqual(gates._quota_marks(self.k), later)


class NoWord(Case):
    """A look at a sign-in that came to no result says nothing about the login."""

    def look(self, program: str, ran) -> str:
        """What is on record after a look at it, whose program ended like that. "" for nothing."""
        k = Kernel(self.home)
        run = mock.Mock(side_effect=[ran])
        with mock.patch.object(login_check, "subprocess", SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired, DEVNULL=None)), \
                mock.patch.multiple(login_check.agents, not_installed=lambda name: None, codex_logged_in=lambda login: True, claude_launch=mock.DEFAULT,
                                    through_egress=mock.DEFAULT, codex_binary=mock.DEFAULT), \
                mock.patch.multiple(login_check.launcher, claude_binary=mock.DEFAULT, prepare_state=mock.DEFAULT, sandboxed_argv=mock.DEFAULT,
                                    build_env=lambda *_: {}, handed_over=lambda *_: ({}, ()), serving_egress=mock.MagicMock()):
            k.login_works(SimpleNamespace(name=program))
        run.assert_called_once()
        gate = gates.logins(k).get(program)
        return gate.why if gate else ""

    def test_it_makes_no_record_and_takes_none_away(self):
        def claude(said: str) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess([], 1, json.dumps({"type": "result", "is_error": True, "result": said}), "")
        cut_off, signed_out = "API Error: Unable to connect to API (ConnectionRefused)", "Not logged in. Please run /login"
        used_up, closed = "You've hit your weekly limit · resets 10pm (Asia/Shanghai)", "This organization has been disabled."
        for program, ran, words, settled in (
                ("claude-code", subprocess.TimeoutExpired("claude", 120), "no result in 120 seconds", False),
                ("claude-code", claude(cut_off), cut_off, False),
                ("claude-code", claude(used_up), used_up, False),
                ("claude-code", claude(closed), closed, True),  # in words that SIA does not know
                ("claude-code", claude(signed_out), signed_out, True),
                ("codex", subprocess.TimeoutExpired("codex", 120), "timed out", False),
                ("codex", OSError("no more processes"), "no more processes", False),
                ("codex", subprocess.CompletedProcess([], 1, "Not logged in", ""), "Not logged in", True)):
            with self.subTest(program, ran=ran):
                k = Kernel(self.home)
                login_check.forget(k, [program])
                self.assertIn(words if settled else "", self.look(program, ran))
                self.assertEqual(program in self.on_record(), settled)
                login_check.mark_broken(k, program, {"id": "a-0001"}, "HTTP 401")
                login_check.look_again(k)
                why = self.look(program, ran)
                self.assertIn(words, why)
                self.assertEqual("HTTP 401" in why, not settled, "what the call was told stands beside it")


class OnRecord(Case):
    """Codex, whose look only finds that somebody is signed in: what stays on record, and until when."""

    def setUp(self) -> None:
        super().setUp()
        self.write(agent={"slots": [{"implementer": "codex", "reviewer": "codex"}]})
        self.k, self.now = Kernel(self.home), time.time()
        for patch in (mock.patch.object(login_check, "check", return_value=""),
                      mock.patch.object(login_check, "time", SimpleNamespace(time=lambda: self.now))):
            patch.start()
            self.addCleanup(patch.stop)
        self.login = self.home / "codex-login" / "auth.json"
        self.login.parent.mkdir()
        self.login.write_text("the first login")

    def refuse(self) -> None:
        login_check.mark_broken(self.k, "codex", {"id": "a-0001"}, "401 Unauthorized")

    def due(self) -> bool:
        return login_check.due(self.k, self.team()) == ["codex"]

    def team(self) -> agents.Team:
        return agents.from_config(self.k.config.checked().agent)

    def look(self) -> bool:
        return self.k.login_works(self.team().adapters["codex"])

    def minutes(self) -> int:
        """Until the next look."""
        began = self.now
        while not self.due():
            self.now += 60
        return round((self.now - began) / 60)

    def announced(self) -> tuple[list[str], list[str]]:
        new, reopened = gates.announce(self.k, gates.paused(self.k, self.k.config.checked(), None))
        return [g.program for g in new], reopened

    def pages(self) -> str:
        return " ".join((status.screen(self.k, 0) + self.k.inbox(beside=status.beside_the_inbox)[1]).split())

    def test_the_rest_before_the_next_look_doubles_up_to_an_hour(self):
        rests = []
        for _ in range(7):
            self.refuse()
            self.refuse()  # another call that was under way
            self.assertFalse(self.look(), "a Run asks for itself, and it is too early")
            rests.append(self.minutes())
            self.assertTrue(self.look())
        self.assertEqual(rests, [5, 10, 20, 40, 60, 60, 60])

    def test_it_is_named_until_a_call_went_through_and_the_person_hears_of_it_twice(self):
        self.refuse()
        self.assertEqual(self.announced(), (["codex"], []))
        for _ in range(3):
            self.minutes()
            self.assertTrue(self.look())
            self.assertEqual((gates.paused_programs(self.k), self.announced()), (set(), ([], [])), "it may work, and nobody knows yet")
            self.assertEqual(gates.paused(self.k, self.k.config.checked(), None), {})
            self.assertFalse(self.due(), "one try is enough")
            held, = json.loads(status.for_a_program(self.k))["held_programs"]
            for said in (self.pages(), held["why"], " ".join(self.k.status()[1].split())):
                self.assertIn("lets the next work try it", said)
            self.refuse()
            self.assertEqual((gates.paused_programs(self.k), self.announced()), ({"codex"}, ([], [])))
        self.minutes()
        self.look()
        self.now += 60
        login_check.went_through(self.k, "codex", "ok", agents.CallOutcome(True, None, "done"), 5)
        self.assertEqual((self.announced(), self.on_record()), (([], ["codex"]), {}))
        self.assertNotIn("does not work", self.pages())

    def test_work_is_looked_for_as_soon_as_its_gate_opens_though_nobody_is_told_yet(self):
        pool = mock.Mock(k=self.k, cfg=self.k.config.checked(), closed={}, next_look=99.0, workers={}, adopted={})
        pool.resumer.verdicts.return_value = []
        self.refuse()
        parallel.Pool.resume_paused(pool, True)
        self.assertEqual(pool.next_look, 99.0)
        self.minutes()
        self.look()
        parallel.Pool.resume_paused(pool, True)
        self.assertEqual((pool.next_look, pool.dm.report.call_count), (0.0, 1))

    def test_the_trouble_of_another_program_in_between_changes_nothing(self):
        self.refuse()
        self.announced()
        self.minutes()
        self.look()
        login_check.mark_broken(self.k, "mcode", {"id": "a-0002"}, "exit code 3")
        self.assertEqual(self.announced(), (["mcode"], []))
        self.now += 60
        login_check.went_through(self.k, "codex", "ok", agents.CallOutcome(True, None, "done"), 5)
        self.assertEqual(self.announced(), ([], ["codex"]))

    def test_a_run_by_hand_may_try_it_too(self):
        self.write(agent={"adapter": "fake", "behaviors": {"implementer": {"result": {"done": "it is there"}}}})
        login_check.mark_broken(self.k, "fake", {"id": "a-0001"}, "Please log in")
        self.sia("run", "Something else")
        self.assertEqual((self.done("fake"), self.on_record()), (1, {}))

    def test_a_look_at_claude_code_is_a_real_call_until_a_call_is_refused_after_it(self):
        claude = SimpleNamespace(name="claude-code")
        for on_record in ([], ["claude-code"]):
            login_check.mark_broken(self.k, "claude-code", {"id": "a-0001"}, "Please log in")
            self.assertEqual(gates.announce(self.k, gates.logins(self.k))[1], [])
            self.now += 300
            self.assertTrue(login_check.look(self.k, claude, None))
            self.assertEqual((list(self.on_record()), self.announced()), (on_record, ([], [])))

    def test_a_config_that_cannot_be_read_hides_none(self):
        self.refuse()
        for broken in ("{", json.dumps({**json.loads(self.config.read_text()), "agent": 7})):
            self.config.write_text(broken)
            held, = json.loads(self.sia("status", "--json"))["held_programs"]
            self.assertEqual((held["name"], held["kind"], "401 Unauthorized" in held["why"]), ("codex", "login", True))

    def test_what_the_person_does_counts_at_once_and_from_the_beginning(self):
        for _ in range(4):
            self.refuse()
            self.minutes()
            self.look()
        self.login.write_text("what a call of Codex itself wrote there")
        self.refuse()
        self.assertFalse(self.due())
        self.announced()
        self.login.write_text("the person signed in once more")
        self.assertTrue(self.due())
        self.assertTrue(self.look())
        self.assertEqual((self.on_record(), self.announced()), ({}, ([], ["codex"])), "also while there is no work that could try it")
        self.refuse()
        self.assertEqual(self.minutes(), 5)

    def test_a_clock_that_was_set_back_holds_nothing_up(self):
        self.refuse()
        self.now -= 7200
        self.assertTrue(self.due())
        self.assertTrue(self.look())
        login_check.went_through(self.k, "codex", "ok", agents.CallOutcome(True, None, "done"), 5)
        self.assertEqual(self.on_record(), {})

    def test_a_resume_by_hand_does_not_wait_for_the_next_look(self):
        self.refuse()
        with mock.patch.object(parallel, "resume", side_effect=lambda *_: self.due()), \
                mock.patch.object(Config, "startable", return_value=(None, None)):
            self.assertTrue(self.k.resume())

    def test_a_person_who_waits_for_a_look_reads_what_it_looks_at(self):
        with mock.patch.object(Config, "startable", return_value=(None, self.team())), contextlib.redirect_stdout(io.StringIO()) as said:
            self.k.preflight()
            self.k.preflight()
        self.assertEqual(said.getvalue(), "SIA first looks whether the login of Codex works. This can take up to 120 seconds.\n", "once an hour")

    def test_only_a_call_since_then_in_which_the_model_answered_says_that_it_works(self):
        some, none = {"input": 0, "output": 3}, {"input": 0, "output": 0}
        for ending, stop, tokens, seconds, works in (
                ("ok", None, None, 5, True), ("ok", None, some, 90, False), ("error", None, None, 5, False), ("error", None, none, 5, False),
                ("error", None, some, 5, True), ("time_limit", None, some, 5, True), ("time_limit", None, None, 5, False),
                ("quota", agents.Quota(), None, 5, False), ("quota", agents.Cap(), some, 5, True), ("stopped", None, none, 5, False),
                ("model", agents.Unavailable(), none, 5, False), ("login", agents.Login(), some, 5, False), ("error", None, None, 0, False)):
            with self.subTest(ending, stop=stop, tokens=tokens, seconds=seconds):
                self.refuse()
                self.now += 60
                login_check.went_through(self.k, "codex", ending, agents.CallOutcome(ending == "ok", None, "", stop=stop, tokens=tokens), seconds)
                self.assertEqual(self.on_record() == {}, works)

    def test_a_record_that_an_older_kernel_wrote_goes_on(self):
        self.refuse()
        f = self.home / "kernel/state/login.json"
        f.write_text(json.dumps({"ok_at": self.now - 9000, "tried_at": self.now, "broken": {
            "codex": {"at": self.now, "attempt": "a-0001", "output": "401"}, "mcode": {"at": self.now, "output": "not signed in"}}}))
        self.assertEqual((self.look(), list(self.on_record()), "tried" in self.on_record()["codex"]), (True, ["codex", "mcode"], True))
        self.assertTrue(login_check.look(self.k, SimpleNamespace(name="mcode"), None))
        self.assertEqual(list(self.on_record()), ["codex"], "no call was refused there, so a look can end it")

    def test_every_kind_of_call_drops_it(self):
        """Those of a Run are above; these are the triage agent's and the core reviewer's."""
        a = {"id": "a-0001", "number": 1, "programs": {"reviewer": "codex"}, "workspace": str(self.person / "a-0001"), "spent_usd": "0",
             "calls": [], "order": {}}
        rules = self.person / "rules.md"
        rules.write_text("Decide by these.")
        self.write(decision_maker={"kind": "cli", "role": str(rules), "policy": str(rules)})
        cfg, adapter = self.k.config.checked(), self.team().adapters["codex"]
        for name, ask in (("triage", lambda: calls.run_triage(self.k, a, "question", "Which colour?")),
                          ("core review", lambda: kernel_flow._ask_reviewer(self.k, a, cfg, adapter, self.person, lambda: 60.0))):
            with self.subTest(name), mock.patch.object(calls, "new_instance"), mock.patch.object(calls, "spend"), \
                    mock.patch.object(type(self.k.runs), "save"), mock.patch.object(Config, "startable", return_value=(cfg, None)), \
                    mock.patch.object(calls, "call", return_value=("ok", agents.CallOutcome(True, None, "done"))):
                self.refuse()
                self.minutes()
                self.look()
                self.now += 60
                ask()
                self.assertEqual(self.on_record(), {})


if __name__ == "__main__":
    unittest.main()
