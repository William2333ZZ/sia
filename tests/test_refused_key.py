"""A model service that no longer takes the key: SIA notices it once, starts nothing in vain, says what to do, and goes on by
itself when the key works again.

The real dispatcher (`sia serve`), its supervisors and the sandbox, with a model service and an agent program on this machine
(tests/model_service.py). The service counts every question that reaches it, the refused ones too.

python3 -m unittest tests.test_refused_key -v
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest import mock

from kernel import agents, doctor, login_check, model_login
from kernel.supervisor import Kernel
from tests import at_terminal, model_service
from tests.model_service import KEY, MODEL
from tests.test_start import NAMED, SECRET, SERVICE

REPO = Path(__file__).resolve().parent.parent
REFUSED = 401, {"error": {"message": "no such key"}}
# bin/sia and the supervisors it starts, with a service that speaks plain http and a script for an installed program.
STAND_INS = model_service.PLAIN_HTTP + """import sys; sys.path.insert(0, {})
from kernel import launcher; launcher.unreadable_in_sandbox = lambda found: ""
"""
SIA = (sys.executable, "-c", STAND_INS.format(repr(str(REPO))) + f"""import os
from kernel import cli, login_check, parallel
parallel.WORKER_BOOT = {STAND_INS.format("sys.argv[1]")!r} + parallel.WORKER_BOOT
login_check.RECHECK_SECONDS = float(os.environ.get("RECHECK", login_check.RECHECK_SECONDS))
sys.exit(cli.main(sys.argv[1:]))""")


class Service(model_service.Service):
    """says: what it answers now instead, as (status, body); None: as it should. questions: (what it said, the question)."""

    def __init__(self, test) -> None:
        self.says, self.questions = None, []
        super().__init__(test)

    def answer(self, path: str, login: str, body: dict) -> tuple[int, dict | str]:
        status, said = self.says or super().answer(path, login, body)
        self.questions.append((status, body["messages"][-1]["content"]))
        return status, said


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a home's path may only be so long (model_login.no_room)
        self.addCleanup(tmp.cleanup)
        self.person = Path(os.path.realpath(tmp.name))
        self.home, self.key = self.person / "h", self.person / "h/kernel/credentials/a-key"
        self.env = {"HOME": str(self.person), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8"}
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

    def sia(self, *args: str, expect: int = 0) -> str:
        p = subprocess.run([*SIA, "--home", str(self.home), *args], env=self.env, capture_output=True, text=True, timeout=30)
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
        return [status for status, _ in self.service.questions]

    def told(self, words: str) -> list[str]:
        """What SIA told the person by itself with these words in it."""
        f = self.home / "kernel/channel/decision-log.jsonl"
        told = [e["text"] for e in map(json.loads, f.read_text().splitlines()) if e["kind"] == "report"] if f.exists() else []
        return [text for text in told if words in text]

    def refused(self) -> None:
        """Wait until the service refused a Run's call, and then long enough for that Run to start a few times more."""
        self.wait_for(lambda: self.events("attempt_paused"))
        time.sleep(5)

    def went_on(self) -> bool:
        """The Run that the refusal stopped, and the Order behind it, have been at work since."""
        return {e["attempt"] for e in self.events("call_finished") if e["outcome"] == "ok"} == {"a-0001", "a-0002"}


class WhileSiaServes(Case):
    def test_it_is_noticed_once_and_a_new_key_carries_everything_on(self):
        self.orders("One", "Two")
        self.service.says = REFUSED
        self.serving()
        self.refused()
        self.assertLessEqual(len(self.said()), 2, "the Run's call, and SIA's own question")
        self.assertEqual([e["action"] for e in self.events("worker_started")], ["start"], "a Run was started in vain")
        told, = self.told("paused dispatching")
        for text in (told, self.sia("status"), self.sia("inbox")):
            text = " ".join(text.split())
            self.assertIn("refused the key", text)
            self.assertIn("cursor-login", text)
            self.assertNotRegex(text, "[Nn]othing (waits|is waiting) for you")
        self.service.says = None
        code, out = at_terminal.run([*SIA, "--home", str(self.home), "cursor-login"], [(SERVICE, ""), (NAMED, ""), (SECRET, KEY)],
                                    self.env, self.person)
        self.assertEqual(code, 0, out)
        self.wait_for(self.went_on, 40)  # and not after RECHECK_SECONDS
        self.assertEqual((len(self.told("paused dispatching")), len(self.told("works again"))), (1, 1))
        self.assertNotIn("cursor-login", self.sia("status") + self.sia("inbox"))

    def test_only_an_answer_of_the_model_repairs_it_and_then_it_goes_on_by_itself(self):
        self.orders("One", "Two")
        self.service.says = REFUSED
        self.serving(RECHECK="1")
        self.wait_for(lambda: self.events("attempt_paused"))
        for says in ((503, "in repair"), (402, "top up first"), (429, "slow down"), (200, "<html>welcome</html>"), REFUSED):
            self.service.says, before = says, len(self.said())
            self.wait_for(lambda: len(self.said()) >= before + 2, 20)
            self.assertEqual(len(self.events("worker_started")), 1, f"a Run was started in vain while the service said {says}")
        self.assertEqual((len(self.told("paused dispatching")), len(self.told("works again"))), (1, 0))
        self.service.says = None
        self.wait_for(self.went_on)


class StoppedAndStartedAgain(Case):
    def test_it_asks_no_more_than_before_and_a_changed_config_counts_at_once(self):
        self.orders("One", "Two")
        self.service.says = REFUSED
        first = self.serving()
        self.refused()
        self.sia("stop")
        first.wait(60)
        before = len(self.said())
        for _ in range(3):  # as the service manager starts it, each minute
            again = self.serving()
            self.wait_for(lambda: again.poll() is not None, 20)
            out = again.stdout.read()
            self.assertEqual(again.returncode, 2, out)
            self.assertIn("refused the key", out)
            self.assertIn("cursor-login", out)
        self.assertEqual((len(self.said()), len(self.events("worker_started"))), (before, 1))
        self.service.says = None
        self.write(parallel_attempts=1)
        self.serving()
        self.wait_for(self.went_on, 40)


class WhatIsAsked(Case):
    """The login check with the question that the dispatcher and `sia serve` hand it."""

    def setUp(self) -> None:
        super().setUp()
        self.k = Kernel(self.home)
        for name, stand_in in (("kernel.login_check.CHECK_EVERY_SECONDS", 0), ("kernel.login_check.RECHECK_SECONDS", 0), (
                "http.client.HTTPSConnection", lambda host, port, timeout, context: HTTPConnection(host, port, timeout=timeout))):
            patch = mock.patch(name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)

    def check(self) -> tuple[bool, bool]:
        """(whether new work may start, whether that is new)"""
        may, _, restored = login_check.gate(self.k, agents.from_config(self.k.config.checked().agent), model_login.still_refused)
        return may, restored

    def test_nothing_as_long_as_no_call_was_refused(self):
        self.service.says = REFUSED
        self.assertEqual([self.check() for _ in range(3)], [(True, False)] * 3)
        self.assertEqual(self.said(), [])

    def test_each_model_that_every_order_needs_and_each_once(self):
        cursor = json.loads(self.config.read_text())["cursor"]
        self.write(cursor={**cursor, "models": {"reviewer": "another", "triage": "a-third"}})
        login_check.mark_broken(self.k, "cursor", {"id": "a-0001"}, "refused")
        self.assertEqual((self.check(), self.said()), ((False, False), [200, 404]))
        self.write(cursor={**cursor, "models": {"reviewer": MODEL, "triage": "a-third"}})
        self.assertEqual((self.check(), self.said()[2:]), ((True, True), [200]))

    def test_opencode_is_asked_about_as_doctor_does(self):
        raw = json.loads(self.config.read_text())
        opencode = {"binary": "/b", "provider": "gw", **raw["cursor"]}
        for api in ("chat", "responses"):  # the second is one that SIA's own question does not use
            with self.subTest(api=api), mock.patch.object(model_login, "_own_word") as program_asks:
                self.write(agent={"slots": [{"implementer": "opencode", "reviewer": "opencode"}]}, opencode={**opencode, "api": api})
                login_check.mark_broken(self.k, "opencode", {"id": "a-0001"}, "refused")
                self.service.questions.clear()
                self.service.says, program_asks.return_value = REFUSED, agents.Unready("refused")
                self.assertEqual(self.check(), (False, False))
                self.service.says = program_asks.return_value = None
                self.assertEqual(self.check(), (True, True))
                self.assertEqual((self.said(), program_asks.call_count), (([401, 200], 0) if api == "chat" else ([], 2)))


if __name__ == "__main__":
    unittest.main()
