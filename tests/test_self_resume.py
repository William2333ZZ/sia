"""A paused Run carries on by itself when what stopped it has gone away (ADR-0033).

Only fake agents and the fake GitHub; no real Claude Code, nothing spent. Same seam as tests/test_parallel: `sia`
commands in a temporary SIA home, looking at exit codes, Run records, events and reports.

One command: python3 -m unittest tests.test_self_resume -v
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import parallel, resuming, supervisor
from kernel.resuming import Now, Settings, decide
from kernel.runs import NO_ANSWER_REASON, STOPPED_REASON
from tests.test_gates import FAILS, Case as GatesCase
from tests.test_orchestration import REPO
from tests.test_parallel import impl_writes


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


class Case(GatesCase):
    def interrupted(self, how: str, parallel: int | None = 2) -> None:
        """One Run is half done when it stops. how:
        crash  - the dispatcher and the Run's own process both died (power, out of memory): nobody recorded the stop;
        term   - the dispatcher got SIGTERM (a service manager restarting it, the machine shutting down);
        cut    - the dispatcher got SIGTERM and was ended before the Run's own process had stopped (the guard waits a few seconds);
        stop   - a person ran `sia stop`;
        ctrl_c - a person pressed Ctrl-C in the terminal of `sia serve`."""
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=60)}, parallel=parallel)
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
        elif how == "cut":
            worker = self.home.attempts()[0]["supervisor_pid"]
            self.addCleanup(lambda: gone(worker) or os.kill(worker, signal.SIGKILL))
            os.kill(worker, signal.SIGSTOP)
            proc.send_signal(signal.SIGTERM)
            self.home.wait_for((self.home.kernel / "state" / "stop").exists)
            proc.kill()
            proc.communicate(timeout=60)
        elif how == "stop":
            r = self.home.sia("stop")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            proc.communicate(timeout=60)
        else:
            proc.send_signal(signal.SIGTERM if how == "term" else signal.SIGINT)
            out, err = proc.communicate(timeout=60)
            self.assertNotIn("Traceback", out + err)
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=parallel)  # quick this time

    def run_(self) -> dict:
        return self.home.attempts()[0]

    def causes(self) -> list:
        return [(e["cause"], e.get("count")) for e in self.home.events("self_resumed")]

    def status(self) -> str:
        r = self.home.sia("status", "--all")
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r.stdout

    def record(self, **changes) -> None:
        f = self.home.kernel / "state" / "attempts" / "a-0001.json"
        a = json.loads(f.read_text())
        a.update(changes)
        f.write_text(json.dumps(a, ensure_ascii=False))


class Crash(Case):
    def test_a_run_whose_processes_died_carries_on_with_the_next_serve_without_a_person(self):
        self.carried_on(2)

    def test_so_it_does_in_a_home_with_one_place(self):
        self.carried_on(None)

    def carried_on(self, parallel: int | None) -> None:
        self.interrupted("crash", parallel)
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
        self.assertIn("Self-resume is off", self.status())
        self.config(self_resume={"enabled": True})
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded")

    def test_resumes_are_spaced_out_capped_per_run_and_then_handed_to_a_person_once(self):
        self.interrupted("crash")
        self.home.sia("status", "--all")  # records the stop
        # It was carried on automatically a moment ago and died again: the next one waits a while.
        self.record(self_resumed=[{"at": time.time(), "cause": "crash"}])
        self.serve(expect=3)
        self.assertEqual(self.run_()["status"], "stopped")
        self.assertEqual(self.causes(), [])
        self.assertIn("it carries on by itself (resume 2)", self.status())
        # Used up (three automatic resumes so far): the person gets one report, and it waits for them.
        self.record(self_resumed=[{"at": 0, "cause": "crash"}] * 3)
        self.serve(expect=3)
        self.serve(expect=3)
        gave_up = self.home.events("self_resume_gave_up")
        self.assertEqual([(e["cause"], e["count"]) for e in gave_up], [("crash", 3)])
        reports = (self.home.kernel / "channel" / "reports.md").read_text()
        self.assertEqual(reports.count("so it does not resume it this time"), 1)
        self.assertIn("Stopped again, it goes to a person", self.status())
        r = self.home.sia("resume", "1", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.run_()["status"], "succeeded")

    def test_a_run_that_had_crashed_before_a_later_sia_stop_still_carries_on_by_itself(self):
        # A stop is a person's when it happens while the person stops SIA: `sia stop` names the Runs still running.
        # This one had stopped already; the stop did not end it.
        self.interrupted("crash")
        r = self.home.sia("stop")
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual((self.run_()["status"], self.run_().get("stop_kind")), ("stopped", "crash"))
        self.assertEqual(self.home.events("stop_requested"), [], "it was no longer running when the stop came")
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded")
        self.assertEqual(self.causes(), [("crash", 1)])


class DeadStart(Case):
    """Live a-0632: its plan wait was over, but the config had moved to programs its own older Kernel does not know.
    Each worker died at startup without touching the Run, and the dispatcher started another, over 30,000 times."""

    UNKNOWN = "names an agent adapter (program) 'fake-codex' that it does not know"

    def pin_to_an_old_kernel(self) -> None:
        """Run 1 stopped part-way on a Kernel that does not know fake-codex, and a slot now uses it."""
        self.interrupted("crash")
        self.two_programs()
        self.status()  # records the stop
        old = self.home.kernel / "kernels" / "old-1"
        shutil.copytree(REPO / "kernel", old / "kernel", ignore=shutil.ignore_patterns("vendor", "__pycache__"))
        with open(old / "kernel" / "agents.py", "a") as f:
            f.write(f"""

_known = _adapter


def _adapter(kind, *args, **kwargs):
    if kind == "fake-codex":
        raise ConfigError(f"SIA did not start: the Kernel config {self.UNKNOWN}")
    return _known(kind, *args, **kwargs)
""")

    def stopped(self, **changes) -> None:
        """Run 1 as it was before its worker first died: paused an hour ago, before the guard last stopped SIA."""
        a = {"status": "stopped", "kernel": "old-1", "stop_kind": "plan", "self_resumed": [],
             "plan_wait": {"program": "fake", "until": time.time() - 1}, "reason": "Plan usage used up", **changes}
        self.record(**a)
        f = self.home.kernel / "state" / "attempts" / "a-0001.json"
        os.utime(f, (time.time() - 3600,) * 2)
        guard = self.home.kernel / "guard"
        guard.mkdir(exist_ok=True)
        resumed = datetime.fromtimestamp(time.time() - 1800).astimezone().isoformat(timespec="seconds")
        (guard / "last-stop.json").write_text(json.dumps({"at": resumed, "resumed_at": resumed}))

    def starts(self) -> int:
        return sum(e["action"] == "resume" for e in self.home.events("worker_started"))

    def serve_starts(self) -> int:
        """How many workers one `sia serve --until-idle` starts for Run 1 before it comes to rest."""
        before = self.starts()
        proc = self.home.background("serve", "--until-idle")
        try:
            self.home.wait_for(lambda: proc.poll() is not None or self.starts() - before > 8)
        finally:
            still_going = proc.poll() is None
            proc.kill()
            out, err = proc.communicate()
        self.assertFalse(still_going, f"started {self.starts() - before} workers and was still going")
        self.assertNotIn("Traceback", out + err)
        return self.starts() - before

    def test_a_run_whose_worker_dies_at_startup_is_given_up_after_the_cap_and_a_person_is_told_once(self):
        self.pin_to_an_old_kernel()
        self.stopped()
        # The start its plan wait was due, then the first automatic resume. The next one is a minute away.
        self.assertEqual(self.serve_starts(), 2)
        a = self.run_()
        self.assertEqual((a["status"], a["stop_kind"], a["resumes"]), ("stopped", "crash", 0))
        self.assertIn(self.UNKNOWN, a["reason"])
        self.assertIn("it carries on by itself (resume 2)", self.status())
        # The count is on the Run: a new dispatcher goes on from it.
        self.config(self_resume={"backoff_seconds": 0})
        self.assertEqual(self.serve_starts(), 2)
        self.assertEqual(self.serve_starts(), 0, "given up")
        a = self.run_()
        self.assertEqual((a["status"], a["stop_kind"]), ("stopped", "crash"))
        self.assertIn(self.UNKNOWN, a["reason"])
        self.assertTrue(Path(a["workspace"]).is_dir())
        self.assertEqual(self.causes(), [("crash", 1), ("crash", 2), ("crash", 3)])
        told = [r for r in (self.home.kernel / "channel" / "reports.md").read_text().split("\n## ") if "Run 1 stopped again" in r]
        self.assertEqual(len(told), 1)
        self.assertIn(self.UNKNOWN, told[0])

    def test_every_stop_the_dispatcher_carries_on_is_counted_when_its_worker_dies(self):
        self.pin_to_an_old_kernel()
        for stop in ({"stop_kind": "seat"}, {"stop_kind": "login"}, {"status": "waiting", "stop_kind": None}):
            with self.subTest(stop=stop):
                self.stopped(**stop)
                self.assertEqual(self.serve_starts(), 2)
                self.assertEqual((self.run_()["status"], self.run_()["stop_kind"]), ("stopped", "crash"))


class GuardStop(Case):
    """`guard stop` (ADR-0023) writes guard/stopped, waits up to 10 s for its own lock, then SIGTERMs the dispatcher
    and every supervisor, and SIGKILLs what is left 5 s later. Whatever it ends is a person's stop, whenever the Run
    started: decided when the stop is recorded, from the mark being there (ADR-0033)."""

    def guard(self) -> Path:
        d = self.home.kernel / "guard"
        d.mkdir(exist_ok=True)
        return d

    def halt(self) -> str:
        at = datetime.now().astimezone().isoformat(timespec="seconds")
        (self.guard() / "stopped").write_text(json.dumps({"at": at, "by": "guard stop"}))
        return at

    def guard_resume(self, at: str) -> None:
        time.sleep(1.1)  # guard times have one-second resolution
        resumed = datetime.now().astimezone().isoformat(timespec="seconds")
        (self.guard() / "last-stop.json").write_text(json.dumps({"at": at, "resumed_at": resumed}))
        (self.guard() / "stopped").unlink()

    def started_inside_the_window(self, sig: int) -> str:
        """A Run the running dispatcher starts after the mark, then ended by the guard with sig."""
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=60)}, parallel=2)
        proc = self.home.background("serve")
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.home.wait_for(lambda: (self.home.kernel / "state").exists())
        time.sleep(2)
        at = self.halt()
        time.sleep(1.1)  # the guard waits for its own lock; the dispatcher keeps going
        self.approve(1)
        self.home.wait_for(lambda: len(self.home.events("call_started")) >= 1)
        worker = self.run_()["supervisor_pid"]
        for pid in (proc.pid, worker):
            os.kill(pid, sig)
        proc.communicate(timeout=60)
        self.home.wait_for(lambda: gone(worker))
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)
        return at

    def test_a_run_started_after_the_mark_and_ended_by_sigterm_waits_for_a_person(self):
        at = self.started_inside_the_window(signal.SIGTERM)
        self.assertEqual((self.run_()["status"], self.run_().get("stop_kind")), ("stopped", "guard"))
        self.guard_resume(at)
        self.serve(expect=3)
        self.assertEqual(self.run_()["status"], "stopped")
        self.assertEqual(self.home.events("self_resumed"), [])
        self.assertIn("the guard's emergency stop", self.status())

    def test_a_run_the_guard_had_to_kill_outright_waits_for_a_person_even_if_recorded_after_guard_resume(self):
        at = self.started_inside_the_window(signal.SIGKILL)
        self.assertEqual(self.run_()["status"], "running", "nobody has recorded the stop yet")
        self.guard_resume(at)
        self.serve(expect=3)
        self.assertEqual((self.run_()["status"], self.run_().get("stop_kind")), ("stopped", "guard"))
        self.assertEqual(self.home.events("self_resumed"), [])
        r = self.home.sia("resume", "1", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.run_()["status"], "succeeded")

    def test_a_sia_stop_does_not_hide_an_emergency_stop_that_came_before_it(self):
        self.interrupted("crash")  # its process is gone, and nobody has recorded why
        self.guard_resume(self.halt())
        self.home.sia("stop")
        self.assertEqual((self.run_()["status"], self.run_().get("stop_kind")), ("stopped", "guard"))

    def test_a_run_that_had_crashed_before_a_sia_stop_carries_on_by_itself_with_a_guard_too(self):
        self.interrupted("crash")
        self.guard()
        r = self.home.sia("stop")
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual((self.run_()["status"], self.run_().get("stop_kind")), ("stopped", "crash"))
        self.guard_resume(json.loads((self.guard() / "stopped").read_text())["at"])
        self.serve()
        self.assertEqual((self.run_()["status"], self.causes()), ("succeeded", [("crash", 1)]))

    def test_nothing_carries_on_by_itself_while_the_mark_is_there(self):
        self.interrupted("crash")
        self.status()  # recorded before the guard stopped anything: a crash
        at = self.halt()
        self.serve(expect=3)
        self.assertEqual(self.causes(), [])
        self.assertIn("someone stopped all of SIA", self.status())
        self.guard_resume(at)
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded")
        self.assertEqual(self.causes(), [("crash", 1)])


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
                    self.assertEqual(a.get("stop_kind"), "person")  # marked by kind since ADR-0038
                    self.serve(expect=3)
                    self.assertEqual(self.run_()["status"], "stopped")
                    self.assertEqual(self.causes(), [])


    def test_a_stop_while_the_new_version_tries_its_own_command_is_no_failure_of_the_change(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)
        config = self.home.kernel / "config.json"
        cfg = json.loads(config.read_text())
        slow = "echo 'import time; time.sleep(6)' >> sia/__init__.py"  # where that command is written, so it holds up nothing else
        cfg["agent"]["behaviors"]["implementer"]["turns"][1]["run"] = [["sh", "-c", slow]]
        config.write_text(json.dumps(cfg, ensure_ascii=False))
        self.approve(1)
        proc = self.home.background("serve")
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.home.wait_for(lambda: any(e["phase"] == "check" for e in self.home.events("segment_ended")))
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=60)
        a = self.run_()
        self.assertEqual((a["status"], a["phase"], a.get("stop_kind")), ("stopped", "check", "service"), a["reason"])
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"])
        self.assertEqual(self.home.running_files()["sia/one.py"], "X = 1\n")

    def test_a_run_that_has_not_stopped_when_the_next_dispatcher_comes_is_stopped_first(self):
        self.interrupted("cut")
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded", self.run_()["reason"])
        self.assertEqual(self.causes(), [("service", 1)])

    def test_a_persons_stop_that_comes_meanwhile_counts(self):
        self.home.setup({}, parallel=2)
        k = self.kernel()
        k.stop_switch.parent.mkdir(parents=True, exist_ok=True)
        k.stop_switch.write_text(supervisor.SERVICE_STOP)
        with mock.patch.object(k, "see_stopped", side_effect=lambda *_: k.stop_switch.write_text("all")):
            parallel._forget_old_stop(k)
        self.assertEqual(k.stop_switch.read_text(), "all")


class NoAnswer(Case):
    def test_a_stop_that_the_runs_own_process_does_not_answer_is_still_a_persons(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=60)}, parallel=2)
        self.approve(1)
        proc = self.home.background("serve")
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.home.wait_for(lambda: len(self.home.events("call_started")) >= 1)
        worker = self.run_()["supervisor_pid"]
        self.addCleanup(lambda: gone(worker) or os.kill(worker, signal.SIGKILL))
        os.kill(worker, signal.SIGSTOP)
        with mock.patch.object(supervisor, "STOP_ACK_SECONDS", 0.5):
            self.assertEqual(self.kernel().stop()[0], 0)
        a = self.run_()
        self.assertEqual((a["status"], a.get("stop_kind"), a["reason"]), ("stopped", "person", NO_ANSWER_REASON))


class TerminalClosed(Case):
    """Closing the terminal `sia serve` runs in sends SIGHUP to its process group. A person did that: the Run is
    stopped like Ctrl-C and waits for them. A serve started with `nohup` ignores SIGHUP and keeps going, as before."""

    def serve_in_a_terminal(self, ignore_hup: bool = False):
        import subprocess
        from tests.test_orchestration import SIA
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=60)}, parallel=2)
        self.approve(1)
        hup = (lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN)) if ignore_hup else None
        proc = subprocess.Popen([*SIA, "--home", str(self.home.path), "serve"], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, start_new_session=True, preexec_fn=hup)
        self.addCleanup(lambda: proc.poll() is None and os.killpg(proc.pid, signal.SIGKILL))
        self.home.wait_for(lambda: len(self.home.events("call_started")) >= 1)
        return proc

    def test_closing_the_terminal_is_a_persons_stop(self):
        proc = self.serve_in_a_terminal()
        worker = self.run_()["supervisor_pid"]
        os.killpg(proc.pid, signal.SIGHUP)
        out, err = proc.communicate(timeout=60)
        self.assertNotIn("Traceback", out + err)
        self.home.wait_for(lambda: gone(worker))
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)
        self.serve(expect=3)
        a = self.run_()
        self.assertEqual((a["status"], a.get("stop_kind"), a["reason"]), ("stopped", "person", STOPPED_REASON))
        self.assertEqual(self.home.events("self_resumed"), [])

    def test_a_serve_started_with_nohup_keeps_going_when_the_terminal_closes(self):
        proc = self.serve_in_a_terminal(ignore_hup=True)
        os.killpg(proc.pid, signal.SIGHUP)
        time.sleep(2)
        self.assertIsNone(proc.poll())
        self.assertEqual(self.run_()["status"], "running")
        os.killpg(proc.pid, signal.SIGINT)
        proc.communicate(timeout=60)


class OneStart(Case):
    """A person runs `sia resume` on a Run just as the dispatcher carries it on by itself: it starts once."""

    def race(self, first: str) -> None:
        self.interrupted("crash")
        self.status()  # recorded: a crash, due now
        commands = {"serve": ("serve",), "resume": ("resume", "1")}
        order = [first, "resume" if first == "serve" else "serve"]
        procs = [self.home.background(*commands[name]) for name in order]
        for p in procs:
            self.addCleanup(lambda p=p: p.poll() is None and p.kill())
        self.home.wait_for(lambda: self.run_()["status"] == "succeeded", timeout=180)
        for p in procs:
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
            p.communicate(timeout=60)
        a = self.run_()
        self.assertEqual(a["resumes"], 1)
        self.assertEqual(len(self.home.events("attempt_resumed")), 1)
        self.assertLessEqual(len(self.home.events("self_resumed")), 1)

    def test_serve_first(self):
        self.race("serve")

    def test_resume_first(self):
        self.race("resume")


class GitHubBlip(Case):
    def test_a_run_stopped_because_github_did_not_answer_carries_on_once_it_answers(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)
        self.approve(1)
        self.home.gh.fail_next("get_issue", -1)
        self.serve(expect=3)
        a = self.run_()
        self.assertEqual((a["status"], a.get("stop_kind")), ("stopped", "github"), a["reason"])
        self.assertEqual(self.causes(), [], "GitHub still does not answer: it waits")
        self.assertIn("GitHub cannot be reached", self.status())
        self.home.gh.fail_next("get_issue", 0)
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded")
        self.assertEqual(self.causes(), [("github", 1)])


# ====================================================================== the decision on its own (no processes)

T = 1_000_000.0


def run(**fields) -> dict:
    return {"id": "a-0001", "number": 1, "status": "stopped", "reason": "", **fields}


class AsBefore(Case):
    """Plan, seat and login stops were carried on by the dispatcher before ADR-0033. They still are, exactly as
    before: when, past which gates, and with which records and events, whether self-resume is on or off."""

    def plan_stopped(self, until: float, **config) -> None:
        self.interrupted("crash")
        if config:
            self.config(**config)
        self.status()  # records the stop
        self.record(stop_kind="plan", plan_wait={"program": "fake", "until": until}, reason="Plan usage used up; carries on by itself at the reset")

    def test_a_plan_wait_carries_on_after_an_unrelated_later_sia_stop(self):
        self.plan_stopped(time.time() - 1)
        r = self.home.sia("stop")
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded", self.run_()["reason"])

    def test_a_plan_wait_carries_on_while_its_programs_failure_gate_is_closed(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=60), 2: FAILS}, parallel=2)
        self.config(pause_after_failures=1)
        one, two = self.approve(2)
        proc = self.home.background("serve")
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.home.wait_for(lambda: self.home.events("dispatch_paused") and any(
            a["status"] == "running" and a["item"]["number"] == one for a in self.home.attempts()))
        self.home.wait_for(lambda: any(e["attempt"] == self.by_item()[one]["id"]
                                       for e in self.home.events("call_started")))
        worker = self.by_item()[one]["supervisor_pid"]
        proc.kill()
        proc.communicate(timeout=60)
        os.kill(worker, signal.SIGKILL)
        self.home.wait_for(lambda: gone(worker))
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}), 2: FAILS}, parallel=2)
        self.config(pause_after_failures=1)
        self.status()
        f = self.home.kernel / "state" / "attempts" / f"{self.by_item()[one]['id']}.json"
        a = json.loads(f.read_text())
        a.update(stop_kind="plan", plan_wait={"program": "fake", "until": time.time() - 1}, reason="Plan usage used up")
        f.write_text(json.dumps(a, ensure_ascii=False))
        self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual([e["gate"] for e in self.home.events("dispatch_paused")], ["failures"])
        self.assertEqual(self.by_item()[one]["status"], "succeeded")

    def test_a_resident_serve_carries_a_plan_wait_on_as_soon_as_the_window_resets(self):
        until = time.time() + 8
        self.plan_stopped(until)
        proc = self.home.background("serve")
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.home.wait_for(lambda: self.home.events("attempt_resumed"), timeout=120)
        resumed = datetime.fromisoformat(self.home.events("attempt_resumed")[0]["time"]).timestamp()
        proc.send_signal(signal.SIGINT)
        proc.communicate(timeout=60)
        self.assertLess(resumed - until, 5, "not held to the dispatcher's 60-second look rounds")

    def test_a_plan_resume_writes_nothing_new_with_self_resume_on(self):
        self.plan_stopped(time.time() - 1)
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded")
        self.assertNotIn("self_resumed", self.run_())
        self.assertEqual(self.home.events("self_resumed"), [])

    def test_a_plan_resume_writes_nothing_new_with_self_resume_off(self):
        self.plan_stopped(time.time() - 1, self_resume={"enabled": False})
        self.serve()
        self.assertEqual(self.run_()["status"], "succeeded")
        self.assertNotIn("self_resumed", self.run_())
        self.assertEqual(self.home.events("self_resumed"), [])


class Decide(unittest.TestCase):
    """The table in ADR-0033, row by row."""

    def verdict(self, a: dict, **now) -> tuple[str, str]:
        v = decide(a, Now(T, **{"can_start": True, **now}))
        return v.when, v.cause

    def test_what_carries_on_by_itself(self):
        rows = [
            (run(status="waiting"), {}, ("now", "answered")),
            # The dispatcher's own loops carry these on, exactly as before ADR-0033; decide only says so.
            (run(stop_kind="plan", plan_wait={"until": T - 1}), {}, ("later", "plan")),
            (run(stop_kind="seat"), {}, ("later", "seat")),
            (run(stop_kind="login"), {"can_start": False}, ("later", "login")),
            (run(stop_kind="plan", plan_wait={"until": 0}), {"person": frozenset({"a-0001"})}, ("later", "plan")),
            (run(stop_kind="person"), {"requested": frozenset({"a-0001"})}, ("later", "seat")),
            (run(stop_kind="crash"), {}, ("now", "crash")),
            (run(stop_kind="service", reason=STOPPED_REASON), {}, ("now", "service")),
            (run(stop_kind="model"), {}, ("now", "model")),
            (run(stop_kind="github"), {}, ("check", "github")),
            (run(stop_kind="github"), {"github": {"sia": False}}, ("later", "github")),
            (run(stop_kind="github"), {"github": {"sia": True}}, ("now", "github")),
            (run(stop_kind="github", order={"desk": "front", "repo": "o/front", "number": 3}),
             {"github": {"sia": True}}, ("check", "github")),  # another repo's answer does not count
            (run(stop_kind="github", project={"name": "front"}, item={"number": 3}),
             {"github": {"sia": True}}, ("check", "github")),  # a project waits for its own repository
            (run(stop_kind="github", project={"name": "front"}), {"github": {"project:front": True}}, ("now", "github")),
            (run(stop_kind="word", project={"name": "front"}), {}, ("check", "word")),
            (run(stop_kind="word", project={"name": "front"}), {"github": {"project:front": False}}, ("later", "word")),
            (run(stop_kind="word", project={"name": "front"}), {"github": {"project:front": True}}, ("now", "word")),
            (run(stop_kind="crash", programs={"implementer": "codex"}), {"closed": frozenset({"codex"})},
             ("later", "crash")),  # a dispatch gate holds its program (ADR-0021)
            (run(stop_kind="crash", programs={"implementer": "codex"}),
             {"closed": frozenset({"codex"}), "failing": frozenset({"codex"})}, ("later", "crash")),  # Runs failed: a person looks first
            (run(stop_kind="crash", programs={"implementer": "codex"}),  # only an outage closed it, and this may be a Run that it waits for
             {"closed": frozenset({"codex"}), "failing": frozenset({"codex"}), "outage": frozenset({"codex"})}, ("now", "crash")),
            (run(stop_kind="model", programs={"implementer": "codex"}), {"closed": frozenset({"codex"})}, ("later", "model")),
            (run(stop_kind="model", programs={"implementer": "codex"}),
             {"closed": frozenset({"codex"}), "failing": frozenset({"codex"})}, ("now", "model")),  # its success opens that gate
            (run(stop_kind="model_gone", programs={"implementer": "codex"}),
             {"closed": frozenset({"codex"}), "failing": frozenset({"codex"})}, ("now", "model_gone")),  # the setup changed
            (run(stop_kind="crash"), {"halted": True}, ("later", "crash")),  # nothing while the guard's mark is there
        ]
        for a, now, want in rows:
            with self.subTest(a=a, now=now):
                self.assertEqual(self.verdict(a, **now), want)

    def test_what_waits_for_a_person(self):
        rows = [
            (run(status="waiting"), {"asked": frozenset({"a-0001"})}, ("person", "waiting")),
            (run(status="waiting"), {"holding": frozenset({"a-0001"})}, ("person", "waiting")),
            (run(status="limit_reached"), {}, ("person", "limit")),
            (run(reason=STOPPED_REASON), {}, ("person", "person")),  # `sia stop`, Ctrl-C
            (run(reason=NO_ANSWER_REASON), {}, ("person", "person")),
            (run(stop_kind="service", reason=STOPPED_REASON), {"person": frozenset({"a-0001"})}, ("person", "person")),
            (run(stop_kind="crash"), {"person": frozenset({"a-0001"})}, ("person", "person")),
            (run(stop_kind="crash"), {"baseless": frozenset({"a-0001"})}, ("person", "kernel")),
            (run(stop_kind="guard", reason=STOPPED_REASON), {}, ("person", "guard")),  # `guard stop` ended it
            (run(reason="SIA 的内核进程意外退出"), {}, ("person", "other")),  # stopped before stops were marked
            (run(reason="这次改动碰了核心文件，要由另一家程序来做核心复审"), {}, ("person", "other")),
            (run(stop_kind="crash"), {"settings": Settings(enabled=False)}, ("person", "crash")),
            (run(status="running"), {}, ("person", "other")),
        ]
        for a, now, want in rows:
            with self.subTest(a=a, now=now):
                self.assertEqual(self.verdict(a, **now), want)

    def test_counted_causes_are_spaced_out_and_capped(self):
        s = Settings(max_per_run=3, backoff_seconds=60.0)  # as a config gives it
        entry = lambda at, cause="crash": {"at": at, "cause": cause}  # noqa: E731
        cases = [
            ([], "now"),
            ([entry(T - 59)], "later"), ([entry(T - 61)], "now"),
            ([entry(0), entry(T - 239)], "later"), ([entry(0), entry(T - 241)], "now"),
            ([entry(0), entry(0), entry(0)], "person"),
            ([entry(0, "plan")] * 5, "now"),  # older records: a plan or seat entry uses up nothing
        ]
        for done, when in cases:
            with self.subTest(done=done):
                v = decide(run(stop_kind="github", self_resumed=done), Now(T, s, True, github={"sia": True}))
                self.assertEqual(v.when, when, v.why)
                self.assertEqual(v.news, when == "person")
        self.assertEqual([resuming.backoff(n, s) for n in (0, 1, 2, 3, 4, 5, 10_000)], [0, 60, 240, 960, 1800, 1800, 1800])
        self.assertEqual([resuming.backoff(n, Settings(backoff_seconds=7200)) for n in (1, 4)], [7200, 7200], "as the person set it")
        self.assertEqual([resuming.backoff(n, Settings(backoff_seconds=0)) for n in (1, 2, 3, 4)], [0, 0, 60, 60], "no try after the other for ever")

    def test_a_model_service_that_was_not_there_is_tried_as_often_as_it_takes(self):
        away = [{"at": T - 1801, "cause": "model"}, {"at": T - 1801, "cause": "model_gone"}] * 500
        for done, kind, when in ((away, "model", "now"), ([*away, {"at": T - 1700, "cause": "model"}], "model", "later"),
                                 (away, "crash", "now"), ([*away, *[{"at": 0, "cause": "crash"}] * 3], "crash", "person"),
                                 ([{"at": T - 1, "cause": "crash"}] * 3, "model", "now")):
            with self.subTest(kind, last=done[-1]):
                self.assertEqual(self.verdict(run(stop_kind=kind, self_resumed=done)), (when, kind))
                if kind == "model":  # nor one that did not have the model, while the config asks for no other
                    a = run(stop_kind="model_gone", gone_model={"model": "m", "fix": "Name another"}, self_resumed=done)
                    self.assertEqual(self.verdict(a, gone=frozenset({"a-0001"})), (when, "model_gone"))
                    self.assertEqual(self.verdict(a), ("now", "model_gone"), "the setup changed")
        for kind in ("model", "model_gone"):
            self.assertEqual(self.verdict(run(stop_kind=kind), settings=Settings(max_per_run=0)), ("person", kind), "0 is never")

    def test_only_the_tries_since_the_last_call_that_went_through_count_for_the_model_service(self):
        tries = [{"at": T - 100, "cause": "model", "calls": n} for n in (1, 2, 3)]
        for outcomes, when, news in (("ok error error error", "later", True), ("error ok error error", "later", False), ("error error error ok", "now", False)):
            with self.subTest(outcomes):
                v = decide(run(stop_kind="model", self_resumed=tries, calls=[{"outcome": x} for x in outcomes.split()]), Now(T, can_start=True))
                self.assertEqual((v.when, v.news), (when, news))

    def test_the_config_key_and_its_mistakes(self):
        self.assertEqual(resuming.settings({}), (Settings(), ""))
        self.assertEqual(resuming.settings({"self_resume": {"enabled": False}})[0].enabled, False)
        self.assertEqual(resuming.settings({"self_resume": {"max_per_run": 0, "backoff_seconds": 5}}),
                         (Settings(True, 0, 5.0), ""))
        for spec, word in ((True, "must be an object"), ({"enabled": "no"}, "enabled"), ({"max_per_run": -1}, "max_per_run"),
                           ({"max_per_run": True}, "max_per_run"), ({"backoff_seconds": "1m"}, "backoff_seconds"),
                           ({"retries": 3}, "unknown settings")):
            with self.subTest(spec=spec):
                s, problem = resuming.settings({"self_resume": spec})
                self.assertFalse(s.enabled, "written wrong means off")
                self.assertIn(word, problem)


class EventLog(unittest.TestCase):
    """Who stopped a Run, as the event log tells it; read once, then only what was appended."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="sia-resume-"))
        self.log = self.dir / "events.jsonl"
        self.history = resuming.History(self.log)

    def tearDown(self) -> None:
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def add(self, event: str, attempt: str | None, at: str) -> None:
        with open(self.log, "a") as f:
            f.write(json.dumps({"time": at, "event": event, "attempt": attempt}) + "\n")

    def test_a_persons_stop_counts_until_the_run_starts_again(self):
        self.add("attempt_started", "a-0001", "2026-12-11T10:00:00+08:00")
        self.add("attempt_started", "a-0002", "2026-12-11T10:00:00+08:00")
        for stopped in ("a-0001", "a-0002", None):
            self.add("stop_requested", stopped, "2026-12-11T10:05:00+08:00")
        self.assertEqual(self.history.read().person, {"a-0001", "a-0002"})
        self.add("attempt_resumed", "a-0001", "2026-12-11T11:00:00+08:00")
        self.assertEqual(self.history.read().person, {"a-0002"})
        # By the order of the events, not their times: a clock that went back changes nothing.
        self.add("attempt_resumed", "a-0002", "2001-01-01T00:00:00+00:00")
        self.assertEqual(self.history.read().person, set())
        # A half-written last line waits for the next read.
        with open(self.log, "a") as f:
            f.write('{"time": "2026-12-11T12:01:00+08:00", "event": "stop_requested", "attempt": "a-0003"')
        self.assertEqual(self.history.read().person, set())
        with open(self.log, "a") as f:
            f.write("}\n")
        self.assertEqual(self.history.read().person, {"a-0003"})


class EndedByGuard(unittest.TestCase):
    """Decided when the stop is recorded: the guard's mark is there, or the record predates the last `guard resume`."""

    def test_the_mark_or_a_record_from_before_guard_resume(self):
        d = Path(tempfile.mkdtemp(prefix="sia-guard-"))
        self.addCleanup(__import__("shutil").rmtree, d, True)
        k = SimpleNamespace(kernel_dir=d, state_dir=d / "state", stopped_by_sia=lambda: False)
        (d / "guard").mkdir()
        k.state_dir.mkdir()
        record = k.state_dir / "a-0001.json"
        record.write_text("{}")
        a = {"id": "a-0001"}
        self.assertFalse(resuming.ended_by_guard(k, a), "never stopped by the guard")
        (d / "guard" / "stopped").write_text("{}")
        self.assertTrue(resuming.ended_by_guard(k, a), "the mark is there")
        k.stopped_by_sia = lambda: True
        self.assertFalse(resuming.ended_by_guard(k, a), "that mark is of a `sia stop`")
        (d / "guard" / "stopped").unlink()
        last = d / "guard" / "last-stop.json"
        for resumed, want in ((record.stat().st_mtime + 60, True), (record.stat().st_mtime - 60, False)):
            text = datetime.fromtimestamp(resumed).astimezone().isoformat(timespec="seconds")
            last.write_text(json.dumps({"at": "2001-01-01T00:00:00+00:00", "resumed_at": text}))
            self.assertEqual(resuming.ended_by_guard(k, a), want, text)
        for junk in ("{broken", "[1]", json.dumps({"resumed_at": 7}), json.dumps({"by": "guard stop"})):
            last.write_text(junk)  # unreadable: counts as just now, a person decides
            self.assertTrue(resuming.ended_by_guard(k, a), junk)
        (d / "guard" / "stopped").write_text(json.dumps({"by": "sia stop"}))
        self.assertTrue(resuming.ended_by_guard(k, a), "a later `sia stop` does not hide it")


if __name__ == "__main__":
    unittest.main()
