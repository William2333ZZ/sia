"""sia switch-sia: replace the part of SIA that can change in the home with the version in a given commit (Order #675).

The source repo is a git repo the test creates: v1 is this code's sia/, v2 has one more file, bare has no sia/.
The first tests run in process, with the "check and swap in" step (landing.drive) replaced by a stand-in that swaps in or fails
straight away,
so they need no sandbox, network or login; the last one runs the real checks with fake agents, and is skipped when the sandbox
cannot run (a skip is not a pass).
Rerun with one command: python3 -m unittest tests.test_sia_switch -v
"""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import landing, sia_switch, version_flow
from kernel.supervisor import Kernel
from tests.test_orchestration import SMALL_WORKFLOW, Home, implementer_ok

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def make_repo(root: Path) -> Path:
    repo = root / "src-repo"
    repo.mkdir()
    shutil.copytree(SMALL_WORKFLOW, repo / "sia", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    subprocess.run([*GIT, "init", "-q", str(repo)], check=True)

    def commit(tag: str) -> None:
        subprocess.run([*GIT, "-C", str(repo), "add", "-A"], check=True)
        subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "-m", tag], check=True)
        subprocess.run([*GIT, "-C", str(repo), "tag", tag], check=True)
    commit("v1")
    (repo / "sia" / "marker_v2.py").write_text("VALUE = 2\n")
    commit("v2")
    shutil.rmtree(repo / "sia")
    (repo / "README.txt").write_text("no sia here\n")
    commit("bare")
    return repo


def installing_drive(k, a, cfg, adapter):
    """Stand-in: every check passes, and the candidate is stored as a new version straight away."""
    st = version_flow.store(k)
    candidate = st.candidates / a["id"] / "tree"
    st.install(candidate, a["change_note"], "0", a["id"], a["base_version"])
    a.update(status="succeeded", phase="done")
    k.runs.save(a)
    return 0, "ok"


def failing_drive(k, a, cfg, adapter):
    """Stand-in: the checks fail, and nothing is switched."""
    a.update(status="failed", phase="done", reason="The self-change check failed")
    k.runs.save(a)
    return 1, "The self-change check failed"


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-sswitch-")))
        cls.repo = make_repo(cls.tmp)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)
        self.home.config(implementer=implementer_ok())

    def run_switch(self, *args: str, drive=installing_drive) -> tuple[int, str]:
        k = Kernel(str(self.home.path))
        version, back = (args[0] if args and args[0] != "--back" else None), "--back" in args
        with mock.patch.object(landing, "drive", drive):
            code, text = sia_switch.command(k, version, back, str(self.repo))
        held = getattr(k, "lock_file", None)
        if held is not None:
            held.close()
        return code, text

    def current(self) -> int:
        return int((self.home.kernel / "versions" / "current").read_text())

    def marker(self, version: int) -> Path:
        return self.home.kernel / "versions" / f"v-{version:04d}" / "tree" / "sia" / "marker_v2.py"

    def test_switch_installs_a_new_version_and_records_it(self) -> None:
        code, text = self.run_switch("v2")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.current(), 2)
        self.assertTrue(self.marker(2).is_file())
        self.assertFalse(self.marker(1).exists())
        ev = self.home.events("sia_switched")[-1]
        self.assertEqual((ev["version"], ev["previous"], ev["ref"]), (2, 1, "v2"))
        self.assertEqual(len(ev["commit"]), 40)
        self.assertEqual(ev["by"], "decision_maker")

    def test_next_run_starts_from_the_new_version(self) -> None:
        self.assertEqual(self.run_switch("v2")[0], 0)
        st = version_flow.store(Kernel(str(self.home.path)))
        dest = self.home.path / "fresh"
        st.fresh_copy(dest)
        self.assertTrue((dest / "sia" / "marker_v2.py").is_file())

    def test_back_returns_to_the_previous_version(self) -> None:
        self.assertEqual(self.run_switch("v2")[0], 0)
        code, text = self.run_switch("--back")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.current(), 1)
        self.assertTrue(self.home.events("sia_switched")[-1]["back"])
        self.assertTrue(self.marker(2).is_file())

    def test_back_without_previous_is_refused(self) -> None:
        code, text = self.run_switch("--back")
        self.assertEqual(code, 2, text)
        self.assertIn("no previous version", text)

    def test_failed_check_leaves_the_running_version_alone(self) -> None:
        code, text = self.run_switch("v2", drive=failing_drive)
        self.assertNotEqual(code, 0)
        self.assertIn("the checks failed", text)
        self.assertEqual(self.current(), 1)
        self.assertEqual(self.home.events("sia_switched"), [])

    def test_refused_while_a_run_is_in_progress(self) -> None:
        self.assertEqual(self.run_switch("v2")[0], 0)
        with open(self.home.kernel / "supervisor.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, text = self.run_switch("v1")
        self.assertEqual(code, 2, text)
        self.assertIn("a Run is going on now", text)
        self.assertEqual(self.current(), 2)

    def test_refused_when_commit_has_no_sia_dir(self) -> None:
        code, text = self.run_switch("bare")
        self.assertEqual(code, 2, text)
        self.assertIn("has no sia/ directory", text)
        self.assertEqual(len(self.home.events("sia_switch_refused")), 1)

    def test_real_checks_install_and_next_run_uses_it(self) -> None:
        r = self.home.sia("switch-sia", "v2", "--repo", str(self.repo))
        if "退出码 71" in r.stdout:
            self.skipTest("the sandbox cannot start here, so the real checks did not run (not a pass)")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.current(), 2)
        self.assertEqual(self.home.sia("switch-sia", "--back").returncode, 0)
        self.assertEqual(self.current(), 1)


if __name__ == "__main__":
    unittest.main()
