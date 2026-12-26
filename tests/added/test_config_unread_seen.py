"""A Kernel config that cannot be read is made visible, and the same reason is not recorded again and again (#802, items 2 and 3 of #710).

After the dispatcher rereads a Kernel config that fails the check: the head of `sia status` says it cannot be read and
why; the alert goes into the guard's ALERT.md (the same channel) and is said to the decision maker once; until it is
fixed, the same reason records only one config_reload_failed and alerts only once.

The dispatcher here is a Pool built directly and told to reread round after round; `sia status` is answered by
another Kernel handle (the command line is another process). No instance, no network, no login.
"""
import dataclasses
import json
import os
import unittest
from unittest import mock

from kernel import agents, kernel_flow, kernel_gate, kernels, launcher, limits, parallel, status, survivors
from kernel.supervisor import Kernel
from tests.added import test_switch_before_config

SAYS = "The Kernel config cannot be read; dispatch stays on the old config"


class Case(test_switch_before_config.Case):
    def break_it(self, **changed) -> str:
        """Writes the config in a form the current Kernel's check fails, rereads for 3 rounds (the file changes again each round); returns the reason the check gave."""
        self.write(**changed)
        for _ in range(3):
            st = self.file.stat()
            os.utime(self.file, ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))
            self.rounds(1)
        with self.assertRaises(Exception) as caught:
            parallel.InUse._read(self.pool.conf)
        return str(caught.exception)

    def mend(self) -> None:
        self.file.write_text(json.dumps({**self.good, "parallel_attempts": 2}))
        self.rounds()

    def status(self) -> str:
        code, text = Kernel(self.home).status()
        self.assertEqual(code, 0)
        return text

    def alerts(self) -> list:
        f = self.home / "kernel" / "guard" / "ALERT.md"
        return [x for x in f.read_text(encoding="utf-8").split("## ") if x] if f.exists() else []


class StatusSaysSo(Case):
    def test_a_config_that_does_not_check_is_named_at_the_top_with_the_reason(self):
        self.assertNotIn(SAYS, self.status())
        why = self.break_it(parallel_attempts=0)
        self.assertTrue(why)
        head = self.status().split("\n\n")[0]
        self.assertTrue(head.startswith(SAYS), head)
        self.assertIn(why, head)

    def test_mended_and_reread_it_is_no_longer_said(self):
        self.break_it(parallel_attempts=0)
        self.assertIn(SAYS, self.status())
        self.mend()
        self.assertEqual(len(self.events("config_reloaded")), 1)
        self.assertNotIn(SAYS, self.status())

    def test_what_a_dispatcher_that_died_left_behind_is_dropped_by_the_next_one(self):
        self.break_it(parallel_attempts=0)
        self.file.write_text(json.dumps(self.good))
        parallel.InUse(self.k, self.pool.cfg)
        self.assertNotIn(SAYS, self.status())


    def test_what_an_older_dispatcher_wrote_down_is_said_as_it_said_it(self):
        self.k.config.unread.write_text(json.dumps({"reason": "limits is missing"}))  # it had only this one thing to say
        self.assertTrue(self.status().startswith(f"{SAYS}. Reason: limits is missing\n"), self.status())


class Guarded(Case):
    def setUp(self) -> None:
        super().setUp()
        (self.home / "kernel" / "guard").mkdir()  # the guard is installed: its folder is there

    def count(self) -> tuple:
        return len(self.events("config_reload_failed")), len(self.alerts()), len(self.dm.said)


class OncePerReason(Guarded):
    def test_three_rounds_of_one_reason_are_one_event_and_one_alert_and_another_reason_one_more(self):
        first = self.break_it(parallel_attempts=0)
        self.assertEqual(self.count(), (1, 1, 1))
        self.assertIn(SAYS, self.alerts()[0])
        self.assertIn(first, self.alerts()[0])
        self.assertIn(first, self.dm.said[0])
        second = self.break_it(models={"nobody": "model-x"})
        self.assertNotEqual(first, second)
        self.assertEqual(self.count(), (2, 2, 2))
        self.assertEqual([e["reason"] for e in self.events("config_reload_failed")], [first[:300], second[:300]])
        self.assertIn(second, self.alerts()[1])
        self.assertIn(second, self.status().split("\n\n")[0])

    def test_after_a_recovery_the_same_reason_counts_as_the_first_again(self):
        first = self.break_it(parallel_attempts=0)
        self.mend()
        self.assertEqual(len(self.events("config_reloaded")), 1)
        self.assertEqual(self.break_it(parallel_attempts=0), first)
        self.assertEqual(self.count(), (2, 2, 2))

    def test_the_decision_maker_is_not_told_twice_and_the_guards_own_alerts_still_reach_them(self):
        self.break_it(parallel_attempts=0)
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(len(self.dm.said), 1)
        with open(self.home / "kernel" / "guard" / "ALERT.md", "a", encoding="utf-8") as f:
            f.write("## 2026-12-13T10:00:00+08:00\n\nguard-says-this\n\n")
        second = self.break_it(models={"nobody": "model-x"})
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(len(self.dm.said), 3)
        self.assertIn("guard-says-this", self.dm.said[1])
        self.assertNotIn(SAYS, self.dm.said[1])
        self.assertIn(second, self.dm.said[2])
        self.assertEqual(len(self.alerts()), 3)
        self.assertEqual(self.events("kernel_line_catch_up_failed"), [])


class ReadsWellAndNoRunMayStart(Guarded):
    """Nothing is wrong with the file, and SIA may start no Run with it all the same. It says that, and goes on once it is over."""

    NO_RUN = "SIA starts no Run now"

    def refused(self, said: dict, *why: str) -> None:
        reason = self.break_it(**said)
        head = self.status().split("\n\n")[0]
        for text in (head, self.alerts()[-1].partition("\n\n")[2], self.dm.said[-1]):
            self.assertTrue(text.startswith(self.NO_RUN), text)
            self.assertIn(limits.refusal_reason(limits.ConfigError(reason)).strip(), text)
            for words in why:
                self.assertIn(words, text)
            self.assertNotIn("cannot be read", text)
        self.assertEqual(self.count(), (1, 1, 1), "once, though each round looks again")

    def goes_on(self, **settings) -> None:
        """What was in the way is put right, and SIA starts Runs again by itself, with the settings that the file has by then."""
        self.rounds(1)
        self.assertNotIn(self.NO_RUN, self.status() + self.screen())
        self.assertEqual(({x: getattr(self.pool.cfg, x) for x in settings}, self.pool.conf.why_not()), (settings, ""))

    def screen(self, serving: bool = True) -> str:
        with mock.patch.object(Kernel, "run_lock_held", return_value=serving):
            return status.screen(Kernel(self.home), 200)

    def beside_the_keychain(self, said: dict, why: str) -> None:
        self.k.record.event("github_unavailable", None)  # `sia status` then goes by what the dispatcher found
        with mock.patch.object(Kernel, "keychain", new_callable=mock.PropertyMock, return_value=True) as keychain:
            self.refused({**said, "parallel_attempts": 3}, why, "claude-login")
            self.assertRegex(self.screen(), rf"sia doctor +{self.NO_RUN}: the Kernel config says")
            self.assertNotIn("edit config.json", self.screen() + self.screen(serving=False))
            (kernel_gate.state_dir(self.k) / "alerts-seen").unlink()
            kernel_flow.catch_up(self.k, self.dm)
            self.assertTrue(self.dm.said[1].startswith(kernel_flow.DISPATCHER_SAYS), "not as the guard's")
            keychain.return_value = False  # the login is stored, and the file stays as it is
            self.goes_on(parallel_attempts=3)

    def test_a_project_that_everyone_may_read_beside_the_keychain(self):
        front = {"repo": "own/front", "branch": "main", "check": ["true"], "public": "own/front"}
        self.beside_the_keychain({"projects": {"front": front}}, "for the project front")

    def test_a_public_queue_beside_the_keychain(self):
        self.beside_the_keychain({"github": {"kind": "fake", "public": True}}, "github.public: true")

    def test_a_home_where_nothing_can_be_cleared_up(self):
        with mock.patch.object(survivors, "blind", return_value="SIA did not start: its home is in the wrong place"):
            self.refused({"parallel_attempts": 3}, "Reason: its home is in the wrong place")

    def unready(self):
        return mock.patch.object(agents.FakeAdapter, "unready", return_value=agents.Unready("Its key is not stored", "Store it"))

    def test_a_program_that_is_not_set_up(self):
        self.k.record.event("github_unavailable", None)  # `sia status` then goes by what the dispatcher found
        with self.unready():
            self.refused({"parallel_attempts": 3}, "Its key is not stored. Store it")
            self.assertRegex(self.screen(), rf"sia doctor +{self.NO_RUN}: Its key is not stored\. Store it")
            self.assertNotIn("edit config.json", self.screen())
        self.goes_on(parallel_attempts=3)

    def test_what_a_dispatcher_that_died_said_of_it_is_not_said_once_it_is_over(self):
        with self.unready():
            self.refused({"parallel_attempts": 3}, "Its key is not stored")
        shown = self.screen(serving=False)
        self.assertNotIn(self.NO_RUN, shown)
        self.assertRegex(shown, r"sia serve +SIA is not running")

    def test_a_program_that_is_not_set_up_once_the_login_is_stored(self):
        self.k.record.event("github_unavailable", None)
        with mock.patch.object(Kernel, "keychain", new_callable=mock.PropertyMock, return_value=True) as keychain:
            with self.unready():
                self.refused({"github": {"kind": "fake", "public": True}, "parallel_attempts": 3}, "claude-login")
                keychain.return_value = False
                self.rounds(2)
                self.assertIn(f"{self.NO_RUN}. Reason: Its key is not stored", self.status())
                self.assertEqual(self.count(), (2, 2, 2))
            self.goes_on(parallel_attempts=3)

    # A program that is no stand-in for tests: any file does, as nothing here starts it.
    CLAUDE = {"agent": {"adapter": "claude-code"}, "tools": {"claude-code": "/usr/bin/true"}, "network": {"proxy": None}}

    def test_a_changed_copy_of_the_skills(self):
        other = dataclasses.replace(launcher.PLUGINS["pstack"], sha256="0" * 64)
        with mock.patch.dict(launcher.PLUGINS, pstack=other):
            self.refused({**self.CLAUDE, "parallel_attempts": 3}, "the skill copy the Kernel holds (pstack", "restore the copy")
        self.goes_on(parallel_attempts=3)

    def test_what_linux_lacks(self):
        with mock.patch.multiple(launcher, SYSTEM="linux", _sandbox_started=set(), sandbox_problem=lambda: "bwrap is not there"):
            self.refused({"parallel_attempts": 3}, "it runs AI only in the sandbox, and bwrap is not there")
        self.goes_on(parallel_attempts=3)

    def test_a_program_that_linux_does_not_run_yet(self):
        with mock.patch.multiple(launcher, SYSTEM="linux", _sandbox_started={launcher.BWRAP}):
            self.refused({**self.CLAUDE, "parallel_attempts": 3}, "Claude Code on Linux is experimental", '"linux"')
        self.goes_on(parallel_attempts=3)


class NoGuardInstalled(Case):
    def test_the_decision_maker_is_told_and_the_guards_directory_is_not_made(self):
        why = self.break_it(parallel_attempts=0)
        self.mend()
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.dm.said), 1)
        self.assertIn(why, self.dm.said[0])
        self.assertEqual(self.events("alert_not_written"), [])
        self.assertFalse((self.home / "kernel" / "guard").exists())
        self.assertEqual(kernels.guard_mark_stopped(self.k), (False, ""))


if __name__ == "__main__":
    unittest.main()
