"""A paused Run carries on by itself when what stopped it has gone away (ADR-0032).

Only fake agents and the fake GitHub; no real Claude Code, nothing spent. Same seam as tests/test_parallel: `sia`
commands in a temporary SIA home, looking at exit codes, Run records, events and reports.

One command: python3 -m unittest tests.test_self_resume -v
"""

from __future__ import annotations

import json
import os
import signal
import time
import unittest
from datetime import datetime

from tests.test_gates import Case as GatesCase
from tests.test_parallel import impl_writes


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


class Case(GatesCase):
    def interrupted(self, how: str) -> None:
        """One Run is half done when it stops. how:
        crash  - the dispatcher and the Run's own process both died (power, out of memory): nobody recorded the stop;
        term   - the dispatcher got SIGTERM (a service manager restarting it, the machine shutting down);
        stop   - a person ran `sia stop`;
        ctrl_c - a person pressed Ctrl-C in the terminal of `sia serve`."""
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=60)}, parallel=2)
        self.approve(1)
        proc = self.home.background("serve")
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.home.wait_for(lambda: len(self.home.events("call_started")) >= 1)
        if how == "crash":
            worker = self.home.attempts()[0]["supervisor_pid"]
            proc.kill()
            proc.communicate(timeout=60)
            os.kill(worker, signal.SIGKILL)
            self.home.wait_for(lambda: gone(worker))
        elif how == "stop":
            r = self.home.sia("stop")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            proc.communicate(timeout=60)
        else:
            proc.send_signal(signal.SIGTERM if how == "term" else signal.SIGINT)
            out, err = proc.communicate(timeout=60)
            self.assertNotIn("Traceback", out + err)
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)  # quick this time

    def run_(self) -> dict:
        return self.home.attempts()[0]

    def causes(self) -> list:
        return [(e["cause"], e.get("count")) for e in self.home.events("self_resumed")]

    def status(self) -> str:
        r = self.home.sia("status")
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r.stdout

    def record(self, **changes) -> None:
        f = self.home.kernel / "state" / "attempts" / "a-0001.json"
        a = json.loads(f.read_text())
        a.update(changes)
        f.write_text(json.dumps(a, ensure_ascii=False))


class Crash(Case):
    def test_a_run_whose_processes_died_carries_on_with_the_next_serve_without_a_person(self):
        self.interrupted("crash")
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["resumes"]), ("succeeded", 1), a["reason"])
        self.assertEqual([x["cause"] for x in a["self_resumed"]], ["crash"])
        self.assertEqual(self.causes(), [("crash", 1)])
        self.assertEqual(self.home.events("resume_requested"), [], "nobody asked for it")

    def test_turned_off_it_waits_for_a_person_and_says_so(self):
        self.interrupted("crash")
        self.config(self_resume={"enabled": False})
        self.serve(expect=3)
        a = self.run_()
        self.assertEqual((a["status"], a.get("stop_kind")), ("stopped", "crash"), a["reason"])
        self.assertEqual(self.causes(), [])
        self.assertIn("自动续做关着", self.status())
        self.config(self_resume={"enabled": True})
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded")

    def test_resumes_are_spaced_out_capped_per_run_and_then_handed_to_a_person_once(self):
        self.interrupted("crash")
        self.home.sia("status")  # records the stop
        # It was carried on automatically a moment ago and died again: the next one waits a while.
        self.record(self_resumed=[{"at": time.time(), "cause": "crash"}])
        self.serve(expect=3)
        self.assertEqual(self.run_()["status"], "stopped")
        self.assertEqual(self.causes(), [])
        self.assertIn("第 2 次自己接着做", self.status())
        # Used up (three automatic resumes so far): the person gets one report, and it waits for them.
        self.record(self_resumed=[{"at": 0, "cause": "crash"}] * 3)
        self.serve(expect=3)
        self.serve(expect=3)
        gave_up = self.home.events("self_resume_gave_up")
        self.assertEqual([(e["cause"], e["count"]) for e in gave_up], [("crash", 3)])
        reports = (self.home.kernel / "channel" / "reports.md").read_text()
        self.assertEqual(reports.count("这次不再自己续做"), 1)
        self.assertIn("再停下就归人看", self.status())
        r = self.home.sia("resume", "1", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.run_()["status"], "succeeded")

    def test_a_run_that_had_started_before_a_hard_stop_waits_for_a_person(self):
        self.interrupted("crash")
        guard = self.home.kernel / "guard"
        guard.mkdir()
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        (guard / "stopped").write_text(json.dumps({"at": now, "by": "guard stop"}))
        self.serve(expect=3)
        self.assertEqual(self.run_()["status"], "stopped")
        self.assertEqual(self.causes(), [])
        self.assertIn("决定方叫停的", self.status())
        # A hard stop long before it started does not count.
        (guard / "stopped").unlink()
        (guard / "last-stop.json").write_text(json.dumps({"at": "2001-01-01T00:00:00+00:00"}))
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded")


class Stops(Case):
    def test_a_run_stopped_by_sigterm_carries_on_but_one_a_person_stopped_waits(self):
        for how in ("term", "stop", "ctrl_c"):
            with self.subTest(how):
                self.setUp()
                self.interrupted(how)
                a = self.run_()
                self.assertEqual(a["status"], "stopped", a["reason"])
                if how == "term":
                    self.assertEqual(a.get("stop_kind"), "service")
                    self.serve()
                    self.assertEqual(self.run_()["status"], "succeeded")
                    self.assertEqual(self.causes(), [("service", 1)])
                else:
                    self.assertNotIn("stop_kind", a)
                    self.serve(expect=3)
                    self.assertEqual(self.run_()["status"], "stopped")
                    self.assertEqual(self.causes(), [])


class GitHubBlip(Case):
    def test_a_run_stopped_because_github_did_not_answer_carries_on_once_it_answers(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)
        self.approve(1)
        self.home.gh.fail_next("get_issue", -1)
        self.serve(expect=3)
        a = self.run_()
        self.assertEqual((a["status"], a.get("stop_kind")), ("stopped", "github"), a["reason"])
        self.assertEqual(self.causes(), [], "GitHub still does not answer: it waits")
        self.assertIn("GitHub 连不上", self.status())
        self.home.gh.fail_next("get_issue", 0)
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded")
        self.assertEqual(self.causes(), [("github", 1)])


if __name__ == "__main__":
    unittest.main()
