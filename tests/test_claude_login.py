"""Claude Code's own long-lived login, a login error handled as a stop, and the login check before dispatch (locked
Order #22).

Fakes only: a fake `claude setup-token` (its output mimics the real lines), a fake agent, fake GitHub.
Rerun with one command: python3 -m unittest tests.test_claude_login -v
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import claude_login, launcher, login_check
from kernel.config import Config
from kernel.supervisor import Kernel
from tests.test_orchestration import Home, implementer_ok

TOKEN = "sk-ant-oat01-" + "Ab3_x-" * 16
FAKE_SETUP = f"""#!{sys.executable}
import sys, time
w = sys.stdout.write
w("Opening browser to sign in\\u2026\\r\\nBrowser didn't open? Use the URL below to sign in\\r\\nhttps://claude.ai/oauth?x=1\\r\\n")
sys.stdout.flush(); time.sleep(0.2)
w("\\x1b[32m\\u2714 Long-lived authentication token created\\x1b[0m\\r\\n")
w("Your OAuth token (valid for 1 year):\\r\\n\\x1b[33m{TOKEN}\\x1b[0m\\r\\n")
w("Store this token securely. You won't be able to see it again.\\r\\n")
sys.stdout.flush()
"""


class SetupTokenIsCapturedNotShown(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-clogin-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = self.tmp / "claude"
        self.fake.write_text(FAKE_SETUP)
        self.fake.chmod(0o755)

    def test_token_goes_to_kernel_storage_only(self):
        out = io.BytesIO()
        r, w = os.pipe()
        os.close(w)  # no keyboard input
        code, text = claude_login.run(self.tmp / "kernel", str(self.fake), dict(os.environ), out, r)
        os.close(r)
        shown = out.getvalue().decode()
        self.assertEqual(code, 0, text)
        self.assertIn("https://claude.ai/oauth", shown)  # the login address shows as usual
        self.assertNotIn("sk-ant", shown + text)
        self.assertNotIn("Your OAuth token", shown)
        f = claude_login.token_file(self.tmp / "kernel")
        self.assertEqual(f.read_text().strip(), TOKEN)
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(f.parent.stat().st_mode), 0o700)

    def test_on_linux_it_first_says_how_to_sign_in_from_another_device(self):
        for system, said in (("linux", True), ("darwin", False)):
            out = io.BytesIO()
            r, w = os.pipe()
            os.close(w)
            code, text = claude_login.run(self.tmp / system, str(self.fake), dict(os.environ), out, r, system=system)
            os.close(r)
            self.assertEqual(code, 0, text)
            shown = out.getvalue()
            self.assertEqual(shown.startswith(claude_login.HEADLESS_HINT), said)
            self.assertNotIn(b"sk-ant", shown)

    def test_filter_holds_back_a_token_split_across_reads(self):
        out = io.BytesIO()
        filt = claude_login.Filter(out)
        for piece in (b"hello sk", b"-an", b"t-oat01-" + b"x" * 40, b" tail"):
            filt.feed(piece)
        self.assertEqual(out.getvalue(), b"hello ")
        self.assertTrue(filt.token().startswith(b"sk-ant-oat01-"))

    def test_no_token_writes_nothing(self):
        self.fake.write_text(f"#!{sys.executable}\nprint('OAuth error: cancelled')\n")
        r, w = os.pipe()
        os.close(w)
        code, text = claude_login.run(self.tmp / "kernel", str(self.fake), dict(os.environ), io.BytesIO(), r)
        os.close(r)
        self.assertEqual(code, 3)
        self.assertIn("No token received", text)
        self.assertFalse(claude_login.has_token(self.tmp / "kernel"))


class InstancesUseTheTokenNotTheKeychain(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-clogin-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "a" / "impl").mkdir(parents=True)
        (self.tmp / "a" / "review").mkdir()

    def test_profile_without_keychain_drops_every_keychain_allowance(self):
        with_kc = launcher.build_profile(launcher.Instance("implementer", self.tmp / "a", self.tmp / "s"))
        without = launcher.build_profile(launcher.Instance("implementer", self.tmp / "a", self.tmp / "s",
                                                           keychain=False))
        for gone in ("Library/Keychains", "com.apple.SecurityServer", ".config/gh"):
            self.assertIn(gone, with_kc)
            self.assertNotIn(gone, without)
        self.assertIn("com.apple.trustd.agent", without)
        inst = launcher.Instance("implementer", self.tmp / "a", self.tmp / "s", keychain=False)
        launcher.prepare_state(inst)
        self.assertFalse((inst.home / "Library/Keychains").exists())
        self.assertNotIn("GH_CONFIG_DIR", launcher.build_env(inst))


@unittest.skipUnless(Path("/usr/bin/sandbox-exec").exists(), "needs macOS sandbox-exec")
class KeychainUnreachableWithoutTheAllowance(unittest.TestCase):
    """With SIA's own login stored, the sandbox cannot find keychain entries, list entry names or read the keychain
    folder. Checks only exit codes and counts, and prints no content."""

    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-clogin-kc-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "a" / "impl").mkdir(parents=True)
        (self.tmp / "a" / "review").mkdir()
        self.inst = launcher.Instance("implementer", self.tmp / "a", self.tmp / "s", keychain=False)

    def sh(self, script: str):
        return launcher.run_sandboxed(self.inst, ["/bin/sh", "-c", script], timeout=60)

    def test_keychain_entries_cannot_be_found_or_listed(self):
        p = self.sh("security find-generic-password -s 'Claude Code-credentials' >/dev/null 2>&1; echo $?")
        self.assertNotEqual(p.stdout.strip(), "0")
        p = self.sh("security dump-keychain 2>/dev/null | grep -c '\"svce\"'")
        self.assertEqual(p.stdout.strip() or "0", "0")
        p = self.sh(f"ls '{launcher.HOME}/Library/Keychains' >/dev/null 2>&1; echo $?")
        self.assertNotEqual(p.stdout.strip(), "0")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)

    def configure(self, implementer: dict, parallel: int = 2, **behaviors) -> None:
        self.home.config(implementer=implementer)
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        cfg["parallel_attempts"] = parallel
        cfg["agent"]["behaviors"].update(behaviors)
        (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))


class TokenReachesTheAgentThroughAPipe(Case):
    def test_agent_reads_the_token_from_the_pipe_and_not_from_its_environment(self):
        self.configure(implementer_ok())
        claude_login.save_token(self.home.kernel, TOKEN.encode())
        self.home.file_and_approve()
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.home.calls()
        want = hashlib.sha256(TOKEN.encode()).hexdigest()[:12]
        self.assertTrue(calls and all(c.get("token_sha") == want for c in calls), calls[:1])
        self.assertFalse(any(c["token_in_env"] for c in calls))
        self.assertEqual(self.home.attempts()[0]["status"], "succeeded")

    def test_without_a_stored_token_nothing_is_passed(self):
        self.configure(implementer_ok())
        self.home.file_and_approve()
        self.home.sia("serve", "--until-idle", timeout=300)
        self.assertFalse(any("token_sha" in c for c in self.home.calls()))


class LoginErrorIsAStopNotAFailure(Case):
    def test_run_stops_keeps_approval_and_resumes_after_the_login_is_fixed(self):
        impl = {"turns": [{"login_error": True}]}
        self.configure(impl)
        n = self.home.file_and_approve()
        r = self.home.sia("serve", "--until-idle", timeout=300)
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "stopped", r.stdout)
        self.assertEqual(a["stop_kind"], "login")
        self.assertIn("has a problem", a["reason"])
        self.assertIn("kept the workspace and the approval", a["reason"])
        self.assertIn("claude-login", a["reason"])
        from kernel.desks import Items
        self.assertTrue(Items(self.home.kernel).get(n).get("approved"))  # the approval stays
        self.assertNotIn("sia-failed", self.home.gh.get_issue(n).get("labels", []))  # not labelled as failed
        self.assertTrue(self.home.events("login_broken"))
        # login broken, and the check says so too: nothing new is dispatched.
        self.configure(impl, login_check="fail")
        self.home.file_and_approve(title="another Order")
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual(len(self.home.attempts()), 1, r.stdout)
        self.assertIn("the login of fake Claude does not work", r.stdout)
        # Fix the login (here: the fake agent stops reporting a login error): SIA looks at its start, the check passes and the
        # stopped Run resumes on its own.
        self.configure(implementer_ok())
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        first = self.home.attempts()[0]
        self.assertEqual(first["status"], "succeeded", first["reason"])
        self.assertEqual(login_check.broken(Kernel(self.home.path)), {})


class LoginCheckBeforeDispatch(Case):
    def test_failed_check_starts_no_work_and_says_what_to_do(self):
        self.configure(implementer_ok(), login_check="fail")
        self.home.file_and_approve()
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("the login of fake Claude does not work", r.stdout)
        self.assertIn("claude-login", r.stdout)
        self.assertEqual(self.home.attempts(), [])
        # The person repairs it and starts SIA at once: what the last check found does not stand in their way.
        self.configure(implementer_ok())
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertEqual((r.returncode, [a["status"] for a in self.home.attempts()]), (0, ["succeeded"]), r.stdout + r.stderr)

    def test_only_a_sign_in_that_finished_takes_the_login_off_the_record(self):
        self.configure(implementer_ok())
        k = Kernel(self.home.path)
        for code, on_record in ((1, ["claude-code"]), (0, [])):
            login_check.mark_broken(k, "claude-code", {"id": "a-0001"}, "Please log in")
            with mock.patch.object(claude_login, "run", return_value=(code, "")), mock.patch.object(Config, "read_machine", return_value=""):
                login_check.sign_in(k, "claude-login")
            self.assertEqual(sorted(login_check.broken(k)), on_record)


class TwoLooksAtOnce(unittest.TestCase):
    def test_a_run_and_the_dispatcher_do_not_use_one_folder_at_the_same_time(self):
        """A Run looks at a login before its call while the dispatcher looks at it too, and the look empties its folder at its end."""
        with tempfile.TemporaryDirectory() as tmp:
            k, inside, most = mock.Mock(home=Path(tmp)), [], []

            def looks(k, root):
                inside.append(root)
                most.append(len(inside))
                time.sleep(0.3)
                inside.pop()
                return ""
            with mock.patch.object(login_check, "_check_claude", looks), mock.patch.object(login_check.agents, "not_installed", return_value=None), \
                    concurrent.futures.ThreadPoolExecutor() as pool:
                self.assertEqual(list(pool.map(lambda _: login_check.check(k, "claude-code"), range(2))), ["", ""])
        self.assertEqual(most, [1, 1])


if __name__ == "__main__":
    unittest.main()
