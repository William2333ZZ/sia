"""Switching the Kernel without stopping work (locked Order #88; ADR-0019).

A fake agent and a fake GitHub. The Kernel repo is a git repo made in the test (copied from this code), with three tags:
v1, v2 (the same state format as v1) and v3 (state format plus one).

Rerun with one command: python3 -m unittest tests.test_kernel_switch -v
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from guard import __main__ as guard
from kernel import desks, kernels, parallel, supervisor, workflow_host
from tests.test_orchestration import REPO, Home, implementer_ok

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def make_kernel_repo(root: Path) -> Path:
    repo = root / "kernel-repo"
    shutil.copytree(REPO, repo, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))
    subprocess.run([*GIT, "init", "-q", str(repo)], check=True)

    def commit(tag: str) -> None:
        subprocess.run([*GIT, "-C", str(repo), "add", "-A"], check=True)
        subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "-m", tag], check=True)
        subprocess.run([*GIT, "-C", str(repo), "tag", tag], check=True)
    # The read-only files the two Kernels show instances differ too (as with seed-launch-6 -> 7 in real runs):
    # the first lacks one of those files; the second adds it back and also changes another one.
    added = repo / "docs" / "adr" / "0015-own-commands-run-in-the-sandbox-with-query-data.md"
    kept = added.read_text()
    added.unlink()
    commit("v1")
    with open(repo / "kernel" / "records.py", "a") as f:
        f.write("\n# the second Kernel (test)\n")
    added.write_text(kept)
    with open(repo / "docs" / "adr" / "README.md", "a") as f:
        f.write("\nA paragraph the second Kernel adds (test).\n")
    commit("v2")
    f = repo / "kernel" / "kernels.py"
    f.write_text(f.read_text().replace("\nSTATE_FORMAT = 1\n", "\nSTATE_FORMAT = 2\n"))
    commit("v3")
    return repo


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kswitch-")))
        cls.repo = make_kernel_repo(cls.tmp)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)
        self.procs: list[subprocess.Popen] = []
        self.addCleanup(self._stop_all)

    def _stop_all(self) -> None:
        for p in self.procs:
            if p.poll() is None:
                p.kill()
                p.wait()

    def configure(self, sleep: float = 0, parallel: int = 2) -> None:
        self.home.config(implementer={**implementer_ok(), "sleep": sleep})
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        cfg["parallel_attempts"] = parallel
        (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))

    def switch(self, *args: str) -> subprocess.CompletedProcess:
        return self.home.sia("switch-kernel", *args)

    def serve_in_background(self, **env: str) -> subprocess.Popen:
        p = subprocess.Popen([str(REPO / "bin" / "sia"), "--home", str(self.home.path), "serve"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**os.environ, **env})
        self.procs.append(p)
        return p

    def wait_for(self, cond, what: str, timeout: float = 120) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.2)
        self.fail(f"never came: {what}")

    def attempt(self, n: int) -> dict:
        a = [x for x in self.home.attempts() if x["number"] == n]
        return a[0] if a else {}

    def kernel_id(self, tag: str) -> str:
        return next(p.name for p in (self.home.kernel / "kernels").iterdir() if p.name.startswith(f"{tag}-"))

    def finish(self, p: subprocess.Popen) -> str:
        self.home.sia("stop")
        out, _ = p.communicate(timeout=120)
        self.assertNotIn("Traceback", out)
        return out


class TheGuardOfTheHome(Case):
    def test_a_switch_that_brings_another_guard_prints_the_command_that_renews_the_one_in_the_home(self):
        self.configure()
        copy = self.home.kernel / "guard"
        renews = lambda kernel: f"\n    python3 {self.home.kernel / 'kernels' / kernel / 'guard'} install --home {self.home.path}\n"
        self.assertNotIn("guard install", self.switch("v1", "--repo", str(self.repo)).stdout, "this home has no guard")
        subprocess.run([sys.executable, str(self.repo / "guard"), "install", "--home", str(self.home.path)], check=True, capture_output=True)
        (copy / "logic.py").write_text("# of an older version\n")
        said = self.switch("v2").stdout + "\n"
        self.assertIn(renews(self.kernel_id("v2")), said)
        subprocess.run([sys.executable, *renews(self.kernel_id("v2")).split()[1:]], check=True, capture_output=True)
        self.assertEqual((copy / "logic.py").read_text(), (self.repo / "guard" / "logic.py").read_text())
        self.assertNotIn("guard install", self.switch("--back").stdout, "both versions have the same one")


class RollingSwitch(Case):
    def test_old_run_finishes_on_its_kernel_new_runs_use_the_new_one(self):
        self.configure(sleep=4)
        r = self.switch("v1", "--repo", str(self.repo))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Switched the Kernel", r.stdout)
        v1 = self.kernel_id("v1")
        self.home.file_and_approve(title="one")
        p = self.serve_in_background()
        self.wait_for(lambda: self.home.events("worker_code"), "the first Run's control process starts")
        r = self.switch("v2")  # from the second time on the repo is remembered
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("The 1 Runs in progress finish on the Kernel each started with", r.stdout)
        self.assertIn("no stop in work", r.stdout)
        v2 = self.kernel_id("v2")
        self.home.file_and_approve(title="two")
        # When the review is done the status is already succeeded but the swap still waits in line (phase is not done); a stop now would stop before the swap.
        self.wait_for(lambda: all(self.attempt(n).get("status") == "succeeded" and self.attempt(n).get("phase") == "done"
                                  for n in (1, 2)), "both Runs finish")
        out = self.finish(p)
        a1, a2 = self.attempt(1), self.attempt(2)
        self.assertEqual((a1["kernel"], a2["kernel"]), (v1, v2))
        code = {e["attempt"]: e["code"] for e in self.home.events("worker_code")}
        self.assertTrue(code["a-0001"].endswith(f"/kernels/{v1}"))
        self.assertTrue(code["a-0002"].endswith(f"/kernels/{v2}"))
        reexec = [e["why"] for e in self.home.events("dispatcher_reexec")]
        # No stop in work: the same serve switched Kernels. The first switch is handed straight to the current Kernel
        # by the entry (kernels.hand_over, no event),
        # so only the one in the middle is left.
        self.assertEqual(reexec, ["rolling"])
        self.assertTrue(self.home.events("workers_adopted"))
        self.assertTrue(self.home.events("version_installed"))  # both Runs made the same change: the one that finished later had nothing new to swap in
        self.assertIn("Stopped:", out)

    def stopped_on_v1_then_resumed_on_v2(self, keep_record: bool) -> dict:
        """Start on the first Kernel and stop halfway; switch to the second Kernel and carry on, and the carrying on runs the second Kernel's code
        (drop the Kernel noted at start, to stand in for a Run started before #88; a-0073 in real runs was like this)."""
        self.configure(sleep=3)
        self.assertEqual(self.switch("v1", "--repo", str(self.repo)).returncode, 0)
        self.home.file_and_approve(title="one")
        p = self.serve_in_background()
        self.wait_for(lambda: self.home.events("call_started"), "the implementer starts")
        self.finish(p)
        a = self.attempt(1)
        self.assertEqual(a["status"], "stopped")
        a.pop("kernel", None)
        if not keep_record:
            a.pop("kernel_visible", None)
        (self.home.kernel / "state" / "attempts" / f"{a['id']}.json").write_text(json.dumps(a, ensure_ascii=False))
        self.assertEqual(self.switch("v2").returncode, 0)
        v2 = self.home.kernel / "kernels" / self.kernel_id("v2")
        # as in real runs: sia-run switches to the new code and carries on
        r = subprocess.run([str(v2 / "bin" / "sia"), "--home", str(self.home.path), "resume"],
                           capture_output=True, text=True, timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        code = [e["code"] for e in self.home.events("worker_code") if e["attempt"] == a["id"]]
        self.assertTrue(code[-1].endswith(f"/kernels/{self.kernel_id('v2')}"), code)
        return self.attempt(1)

    def test_kernel_files_changed_by_the_switch_are_not_counted_against_the_run(self):
        a = self.stopped_on_v1_then_resumed_on_v2(keep_record=True)
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertFalse(self.home.events("kernel_files_handed_back"))

    def test_run_started_before_the_record_uses_its_stored_starting_point(self):
        a = self.stopped_on_v1_then_resumed_on_v2(keep_record=False)
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertFalse(self.home.events("kernel_files_handed_back"))

    def test_back_returns_to_the_previous_kernel(self):
        self.configure()
        self.switch("v1", "--repo", str(self.repo))
        self.switch("v2")
        r = self.switch("--back")
        self.assertEqual(r.returncode, 0, r.stdout)
        st = json.loads((self.home.kernel / "kernels" / "current.json").read_text())
        self.assertEqual(st["current"], self.kernel_id("v1"))
        r = self.switch("v1")
        self.assertIn("already this copy", r.stdout)

    def test_what_a_kernel_had_begun_goes_on_with_the_one_that_the_guard_went_back_to(self):
        """The guard's own steps: it goes back, ends the dispatcher and starts it anew from the Kernel before."""
        self.configure(sleep=3)
        self.switch("v1", "--repo", str(self.repo))
        self.switch("v2")
        v1, v2 = self.kernel_id("v1"), self.kernel_id("v2")
        self.home.file_and_approve(title="one")
        p = self.serve_in_background()
        self.wait_for(lambda: self.home.events("call_started"), "the implementer starts")
        self.assertEqual(self.attempt(1)["kernel"], v2)
        paths = guard.Paths(self.home.path)
        # The signal waits while the dispatcher is held, so it comes before the dispatcher can change over by itself.
        p.send_signal(signal.SIGSTOP)
        p.send_signal(signal.SIGTERM)
        self.assertTrue(guard.apply_rollback(paths, {"from": v2, "to": v1, "why": "its heartbeat stopped"}))
        p.send_signal(signal.SIGCONT)
        self.assertTrue(guard.apply_restart(paths, v1))
        self.procs.append(paths.restarted)
        self.assertNotIn("Traceback", p.communicate(timeout=60)[0])
        self.wait_for(lambda: self.attempt(1).get("phase") == "done", "the Run finishes with nobody's help")
        self.home.sia("stop")
        a = self.attempt(1)
        self.assertEqual((a["status"], a["kernel"]), ("succeeded", v1), a["reason"])
        self.assertEqual([Path(e["code"]).name for e in self.home.events("worker_code")], [v2, v1])
        self.assertEqual([e["cause"] for e in self.home.events("self_resumed")], ["service"])
        k = supervisor.Kernel(self.home.path)
        self.assertEqual([kernels.taken_out(k, x) for x in (v1, v2)], [False, True])
        self.switch("v2")
        self.assertFalse(kernels.taken_out(k, v2), "a person put it in use again")
        self.assertFalse(self.home.events("kernel_files_handed_back"))

    def test_a_stop_that_comes_just_before_the_dispatcher_changes_over_is_not_lost(self):
        """After this round looked for one: a signal, `sia stop`, and a signal when the config changed with the Kernel (#792)."""
        self.configure()
        config = self.home.kernel / "config.json"
        for by, changed in (("signal", False), ("sia stop", False), ("signal", True)):
            with self.subTest(by, config_changed=changed):
                k = supervisor.Kernel(self.home.path)
                pool = parallel.Pool.open(k, k.config.startable(k)[0], desks.sia(k), workflow_host.decision_maker(k), [], resident=True)
                other = Path("the-other-kernel")
                if changed:
                    config.write_text(config.read_text() + " ")
                    pool.asked_new = (other.name, parallel._stamp(k.config.real), True)

                def switched(k):
                    if by == "signal":
                        k.signalled = signal.SIGTERM
                    else:
                        k.stop_switch.write_text("all")
                    return other
                with mock.patch.object(kernels, "should_reexec", switched), mock.patch.object(kernels, "reexec") as changes_over, \
                        mock.patch.object(pool, "look_around") as goes_on:
                    self.assertTrue(pool.tick())
                    changes_over.assert_not_called()
                    goes_on.assert_not_called()
                    self.assertFalse(pool.tick(), "the next round stops")
                self.assertFalse(k.stop_switch.exists())

    def test_a_signal_ends_the_dispatcher_from_the_moment_in_which_it_changes_over(self):
        """The process would forget it, and nothing is at work in this process then."""
        self.configure()
        k = supervisor.Kernel(self.home.path)
        pool = parallel.Pool.open(k, k.config.startable(k)[0], desks.sia(k), workflow_host.decision_maker(k), [], resident=True)
        signals, seen = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP), []
        with mock.patch.dict(os.environ), mock.patch.object(kernels, "reexec", lambda *_: seen.extend(map(signal.getsignal, signals))):
            pool.change_over(Path("the-other-kernel"))
            self.assertEqual(os.environ[kernels.CHANGED_OVER], str(os.getpid()))
        self.assertEqual(seen, [signal.SIG_DFL] * 3)
        self.assertNotIn(signal.SIG_DFL, map(signal.getsignal, signals))

    def between_two_kernels(self, **env: str) -> subprocess.Popen:
        """A dispatcher that has just left its Kernel, and comes up with the next one three seconds later."""
        self.configure()
        self.switch("v1", "--repo", str(self.repo))
        late = self.repo / "bin" / "sia"
        text = late.read_text()
        late.write_text(text.replace("import sys\n", f"import os, sys, time\nif {kernels.CHANGED_OVER!r} in os.environ:\n    time.sleep(3)\n", 1))
        for args in (("commit", "-qam", "late"), ("tag", "-f", "late"), ("reset", "-q", "--hard", "v3")):
            subprocess.run([*GIT, "-C", str(self.repo), *args], check=True)
        p = self.serve_in_background(**env)
        self.wait_for(lambda: self.home.events("idle_waiting"), "it waits for work")
        self.assertEqual(self.switch("late").returncode, 0)
        self.wait_for(lambda: self.home.events("dispatcher_reexec"), "it changes over")
        return p

    def stops(self, p: subprocess.Popen) -> None:
        out, _ = p.communicate(timeout=20)
        self.assertEqual(p.returncode, 0, out)

    def stopped_by_command(self, p: subprocess.Popen) -> None:
        r = self.home.sia("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("SIA has stopped", r.stdout)
        self.stops(p)

    def test_sia_stop_counts_while_the_dispatcher_is_between_two_kernels(self):
        self.stopped_by_command(self.between_two_kernels())

    def test_sia_stop_says_so_when_the_one_of_the_service_ends_at_its_mark(self):
        """It never takes the lock again."""
        self.stopped_by_command(self.between_two_kernels(SIA_SERVICE="1"))

    def test_what_sia_stop_wrote_just_before_the_dispatcher_left_still_counts(self):
        p = self.between_two_kernels()
        (self.home.kernel / "state" / "stop").write_text("all")
        self.stops(p)

    def test_unknown_version_is_refused_in_plain_words(self):
        self.configure()
        r = self.switch("no-such-tag", "--repo", str(self.repo))
        self.assertEqual(r.returncode, 2)
        self.assertIn("The Kernel was not switched", r.stdout)
        self.assertNotIn("Traceback", r.stdout + r.stderr)


class DrainWhenFormatsDiffer(Case):
    def test_incompatible_format_drains_then_switches_and_keeps_dispatching(self):
        self.configure(sleep=4)
        self.switch("v1", "--repo", str(self.repo))
        self.home.file_and_approve(title="one")
        p = self.serve_in_background()
        self.wait_for(lambda: self.home.events("worker_code"), "the first Run starts")
        r = self.switch("v3")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("it drains instead", r.stdout)
        self.assertIn("Run 1 (", r.stdout)
        self.home.file_and_approve(title="two")
        self.wait_for(lambda: self.attempt(2).get("status") == "succeeded" and self.attempt(2).get("phase") == "done", "the second Run finishes", timeout=180)
        self.finish(p)
        a1, a2 = self.attempt(1), self.attempt(2)
        self.assertEqual((a1["kernel"], a2["kernel"]), (self.kernel_id("v1"), self.kernel_id("v3")))
        ev = self.home.events()
        ended = next(i for i, e in enumerate(ev) if e["event"] == "attempt_ended" and e["attempt"] == "a-0001")
        started = next(i for i, e in enumerate(ev) if e["event"] == "attempt_started" and e["attempt"] == "a-0002")
        self.assertLess(ended, started)  # nothing new dispatched while draining
        self.assertEqual([e["mode"] for e in self.home.events("kernel_switched")][-1], "drained")


class CrashDuringSwitch(Case):
    def test_half_stored_copy_is_cleaned_and_pending_drain_survives_a_restart(self):
        self.configure()
        self.switch("v1", "--repo", str(self.repo))
        store = self.home.kernel / "kernels"
        half = store / ".tmp-99999-v2-deadbeef" / "kernel"  # left by a crash halfway through storing last time. The copy of a frozen tree is read-only
        half.mkdir(parents=True)
        (half / "status.py").write_text("")
        half.chmod(0o555)
        self.addCleanup(lambda: half.exists() and half.chmod(0o755))
        st = json.loads((store / "current.json").read_text())
        self.switch("v3")  # no Run running: swap in straight away
        self.assertFalse(any(p.name.startswith(".tmp-") for p in store.iterdir()))
        # Stand in for "a crash while draining": it notes it should switch back to v1, and the dispatch process is
        # gone. Serving again with nothing running swaps in first, then dispatches.
        st = json.loads((store / "current.json").read_text())
        st["pending"] = {"target": self.kernel_id("v1"), "from": st["current"], "since": 0}
        (store / "current.json").write_text(json.dumps(st))
        self.home.file_and_approve(title="one")
        r = self.home.sia("serve", "--until-idle", timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.attempt(1)["kernel"], self.kernel_id("v1"))
        self.assertEqual(self.attempt(1)["status"], "succeeded")


class ConfigReloadWithoutRestart(Case):
    def test_new_runs_use_the_changed_config_running_ones_keep_theirs(self):
        self.configure(sleep=3, parallel=2)
        self.home.file_and_approve(title="one")
        p = self.serve_in_background()
        self.wait_for(lambda: self.attempt(1).get("programs"), "the first Run settles its programs")
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        cfg["agent"] = {"slots": [{"implementer": "fake-codex", "reviewer": "fake-codex"}],
                        "behaviors": cfg["agent"]["behaviors"]}
        cfg["parallel_attempts"] = 3
        (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        self.wait_for(lambda: self.home.events("config_reloaded"), "the dispatch process reads the config again")
        self.home.file_and_approve(title="two")
        # When the review is done the status is already succeeded but the swap still waits in line (phase is not done); a stop now would stop before the swap.
        self.wait_for(lambda: all(self.attempt(n).get("status") == "succeeded" and self.attempt(n).get("phase") == "done"
                                  for n in (1, 2)), "both Runs finish")
        self.finish(p)
        self.assertEqual(self.attempt(1)["programs"], {"implementer": "fake", "reviewer": "fake"})
        self.assertEqual(self.attempt(2)["programs"], {"implementer": "fake-codex", "reviewer": "fake-codex"})
        self.assertEqual(self.home.events("config_reloaded")[-1]["parallel"], 3)



class AskTheTargetFirst(Case):
    """`sia switch-kernel` asks the target Kernel, in a process of its own, whether it would start with the Kernel
    config as it is now (kernels.would_start), and refuses with what it said, unless the person switches anyway."""

    def test_a_kernel_that_would_not_start_is_refused_with_its_reason(self):
        config_py = self.repo / "kernel" / "config.py"
        config_py.write_text(config_py.read_text().replace(
            "        cfg, team = check(self.file, self.change)\n",
            "        cfg, team = check(self.file, self.change)\n"
            "        if 'only_in_v5' not in self.raw():\n"
            "            raise limits.ConfigError('SIA did not start: the Kernel config lacks only_in_v5.')\n", 1))
        subprocess.run([*GIT, "-C", str(self.repo), "commit", "-q", "-am", "v5"], check=True)
        subprocess.run([*GIT, "-C", str(self.repo), "tag", "v5"], check=True)
        self.configure()

        def current() -> str:
            return json.loads((self.home.kernel / "kernels" / "current.json").read_text())["current"]
        r = self.switch("v5", "--repo", str(self.repo))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn(f"the Kernel {self.kernel_id('v5')} would not start with the Kernel config as it is now: SIA "
                      "did not start: the Kernel config lacks only_in_v5. Change the config first", r.stdout)
        self.assertNotEqual(current(), self.kernel_id("v5"))
        self.assertTrue(self.home.events("kernel_switch_refused"))
        r = self.switch("v5", "--even-if-it-cannot-start")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(current(), self.kernel_id("v5"))
        r = self.switch("--back")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Going back is never asked and never refused (an older Kernel cannot answer the question at all): here the
        # Kernel "before" is v5, which would not start with this config, and --back still switches.
        r = self.switch("--back")
        self.assertEqual((r.returncode, current()), (0, self.kernel_id("v5")), r.stdout + r.stderr)
        r = self.switch("--back")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotEqual(current(), self.kernel_id("v5"))
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        (self.home.kernel / "config.json").write_text(json.dumps({**cfg, "only_in_v5": True}))
        r = self.switch("v5")  # with the key it would start: switched without being told to
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(current(), self.kernel_id("v5"))


class CommandsRunOnTheCurrentKernel(Case):
    """After a Kernel switch, one-off commands typed through the entry bin/sia (status and the like) also run the current Kernel's code, not only serve.
    In real runs the entry sia-run stayed at seed-launch-7; after switching to seed-launch-10, `sia status` was still the old code
    and did not show the "total_usd has been removed" hint."""

    def test_status_from_the_entry_uses_the_current_kernel(self):
        limits = self.repo / "kernel" / "limits.py"
        limits.write_text(limits.read_text().replace(
            '"The total cost limit total_usd is gone (ADR-0021)', '"(fourth Kernel) The total cost limit total_usd is gone (ADR-0021)'))
        subprocess.run([*GIT, "-C", str(self.repo), "commit", "-q", "-am", "v4"], check=True)
        subprocess.run([*GIT, "-C", str(self.repo), "tag", "v4"], check=True)
        self.configure()
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        cfg["limits"]["total_usd"] = 1000000
        (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        self.home.file_and_approve(title="one")
        self.home.sia("serve", "--until-idle", timeout=300)
        r = self.switch("v4", "--repo", str(self.repo))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.home.sia("status", "--all")  # the entry is this code (REPO/bin/sia), not the fourth Kernel
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("(fourth Kernel) The total cost limit total_usd is gone", r.stdout)
        # The switch itself still runs through the entry: if the new Kernel is broken, you can still switch back.
        r = self.switch("--back")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("第四份内核", self.home.sia("status", "--all").stdout)


if __name__ == "__main__":
    unittest.main()
