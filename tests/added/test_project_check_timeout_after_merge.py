"""Order #1316: after a merge, only a project check that ran to its end and failed goes back to the builder.

A project's check that ran out of time (a short checks_timeout_seconds) gives no result a builder can repair.
Before the fix, a failure without an exit code was still sent back while the Run had hand-backs left, so a
timeout after a merge started the builder and the reviewer again. Here a real `sia serve` loop works an Order
for an external project while someone commits another file to the project's branch after the checkout, and a
check that sleeps once that file is there runs out of time after the merge. The Run ends as failed, its reason
names the time, and the builder is not started again. The same test then shows a check that runs to its end
and fails after the merge: it still goes back, and the builder fixes the work.

The outer sandbox cannot start instances or a nested macOS sandbox, so the sandbox command line is replaced by
the plain one, and the sandbox setup and process sweep are stubbed, as in tests/added/test_run_gives_way.py.
Git, the project repo, the work copy and the agent calls are real; no network, no login.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SMALL_WORKFLOW = REPO / "tests" / "fixtures" / "small_workflow"
LIMITS = {"per_attempt_usd": 5.0, "per_attempt_minutes": 10, "total_usd": 50.0}
TIMEOUT_SECONDS = 1

# Imported by the dispatcher and by the Run's supervisor (parallel.WORKER_BOOT): a nested sandbox cannot start
# here, so the sandbox command line is replaced by the plain one and the environment for an instance is copied
# from launcher.build_env, without the macOS-only GH_CONFIG_DIR link (the fake agent needs no login).
SHIM = '''\
import os
from kernel import launcher, sandbox_run, survivors


def plain_env(inst, launch=launcher.PLAIN):
    env = dict(os.environ)
    env.update({"HOME": str(inst.home), "TMPDIR": str(inst.tmp) + "/", "USER": os.environ.get("USER", "sia"),
                "LOGNAME": os.environ.get("USER", "sia"), "SHELL": "/bin/zsh", "LANG": "en_US.UTF-8",
                "GIT_TERMINAL_PROMPT": "0", "NO_PROXY": "localhost,127.0.0.1,::1,.local"})
    return env


def patch(worker_boot=None):
    launcher.sandboxed_argv = lambda inst, argv, *rest, **named: list(argv)
    launcher.build_env = plain_env
    survivors.blind = lambda home: ""
    survivors.clear = lambda attempt_dir: (0, 0)
    if worker_boot is not None:
        from kernel import parallel
        parallel.WORKER_BOOT = worker_boot
'''

DISPATCHER = '''\
import sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[3])
import shim
worker_boot = (
    "import sys; sys.path.insert(0, sys.argv[1]); sys.path.insert(0, %r); "
    "import shim; shim.patch(); from kernel import parallel; "
    "sys.exit(parallel.worker_main(*sys.argv[2:]))" % sys.argv[3])
shim.patch(worker_boot)
from kernel.supervisor import Kernel
from kernel import parallel
code, text = parallel.serve(Kernel(sys.argv[2]), until_idle=True)
print("SERVE_EXIT", code, flush=True)
'''


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"}
    return subprocess.run(["/usr/bin/git", "-c", "init.defaultBranch=main", "-c", "maintenance.auto=false", *args],
                          cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


class Scenario:
    """One external-project Run in a throwaway home, with someone's commit to the branch after the checkout."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.home = tmp / "home"
        self.kernel = self.home / "kernel"
        (tmp / "shim.py").write_text(SHIM, encoding="utf-8")

    def gh(self):
        from kernel.github_channel import FakeGitHub
        return FakeGitHub(self.kernel / "state" / "projects" / "front" / "fake-github.json")

    def remote(self) -> Path:
        return self.gh()._repo()

    def seed(self, files: dict[str, str]) -> None:
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            git(work, "init", "-q")
            for rel, text in files.items():
                (work / rel).parent.mkdir(parents=True, exist_ok=True)
                (work / rel).write_text(text)
            git(work, "add", "-A")
            git(work, "commit", "-q", "-m", "what the project had")
            git(work, "push", "-q", str(self.remote()), "HEAD:refs/heads/main")

    def seed_more(self, name: str) -> None:
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            git(work, "clone", "-q", "-b", "main", str(self.remote()), "w")
            (work / "w" / name).write_text("theirs\n")
            git(work / "w", "add", "-A")
            git(work / "w", "commit", "-q", "-m", "meanwhile")
            git(work / "w", "push", "-q", "origin", "HEAD:main")

    def files_on_main(self) -> dict[str, str]:
        repo = self.remote()
        listed = git(repo, "--git-dir", str(repo), "ls-tree", "-r", "--name-only", "main").split()
        return {rel: git(repo, "--git-dir", str(repo), "show", f"main:{rel}") for rel in listed}

    def sia(self, *args: str, timeout: float = 120) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(REPO / "bin" / "sia"), "--home", str(self.home), *args],
                              capture_output=True, text=True, timeout=timeout)

    def configure(self, check: str, behaviors: dict) -> None:
        cfg = {
            "limits": LIMITS,
            "sia_code_dir": str(SMALL_WORKFLOW),
            "agent": {"adapter": "fake", "behaviors": behaviors},
            "github": {"kind": "fake"},
            "decision_maker": {"kind": "fake"},
            "parallel_attempts": 1,
            "checks_timeout_seconds": TIMEOUT_SECONDS,
        }
        self.kernel.mkdir(parents=True, exist_ok=True)
        (self.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        r = self.sia("project", "add", "front", "someone/sia-front", "--check", check)
        assert r.returncode == 0, r.stdout + r.stderr

    def approve(self) -> None:
        from kernel.github_channel import FakeGitHub
        n = FakeGitHub(self.kernel / "state" / "fake-github.json").create_issue(
            "make the home page", "Acceptance: there is app.txt.", labels=("project:front",))
        r = self.sia("approve", str(n))
        assert r.returncode == 0, r.stdout + r.stderr

    def attempts(self) -> list[dict]:
        d = self.kernel / "state" / "attempts"
        return [json.loads(p.read_text()) for p in sorted(d.glob("*.json"))]

    def events(self, kind: str) -> list[dict]:
        f = self.kernel / "records" / "events.jsonl"
        if not f.exists():
            return []
        return [e for e in map(json.loads, f.read_text().splitlines()) if e["event"] == kind]

    def calls(self) -> list[dict]:
        out = []
        for f in sorted((self.home / "work").glob("*/*/.sia/fake-calls.jsonl")):
            out += [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
        return out

    def run(self, check: str, behaviors: dict) -> dict:
        self.seed({"README.md": "front end\n"})
        self.configure(check, behaviors)
        self.approve()
        proc = subprocess.Popen([sys.executable, "-c", DISPATCHER, str(REPO), str(self.home), str(self.tmp)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                done = self.attempts()
                if done and done[0].get("project", {}).get("base_commit"):
                    break
                if proc.poll() is not None:
                    out, _ = proc.communicate()
                    raise AssertionError("serve ended before the project checkout:\n" + out)
                time.sleep(0.2)
            else:
                raise AssertionError("waited 120 seconds in vain for the project checkout")
            self.seed_more("other.txt")
            out, _ = proc.communicate(timeout=300)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        assert "SERVE_EXIT" in out, out
        assert "Traceback" not in out, out
        return self.attempts()[0]


def passing_review() -> dict:
    note = {"change-note.md": "What changed: app. Why: the Order. Evidence: tests pass."}
    return {"turns": [{"result": {"verdict": "pass", "report": "good"}, "write_files": note},
                      {"result": {"done": True}}]}


def first_builder() -> dict:
    return {"turns": [{"result": {"skill": "implement"}},
                      {"write_files": {"app.txt": "home page\n"}, "commit": "add it",
                       "result": {"handoff": "review"}},
                      {"result": {"done": "done"}}]}


def fixing_builder() -> dict:
    """The same builder, handed back after the merge: it adds the file the check wants and hands over again."""
    fix = {"turns": [{"result": {"skill": "implement"}},
                     {"write_files": {"fixed.txt": "fixed\n"}, "commit": "add fixed",
                      "result": {"handoff": "review"}},
                     {"result": {"done": "done"}}]}
    return {**first_builder(), "when_prompt": {"a check failed after the merge": fix}}


class AfterAMerge(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-order-1316-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def scenario(self, check: str, behaviors: dict) -> Scenario:
        tmp = Path(tempfile.mkdtemp(dir=self.tmp, prefix="s-"))
        s = Scenario(tmp)
        s.result = s.run(check, behaviors)
        return s

    def test_the_same_merge_sends_back_a_check_that_failed_and_not_one_that_gave_no_result(self):
        # A check that runs to its end and fails after the merge still goes back; the builder fixes it.
        passing = self.scenario("sh -c 'test ! -f other.txt || test -f fixed.txt'",
                                {"implementer": fixing_builder(), "reviewer": passing_review()})
        a = passing.result
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(a.get("merge_rounds"), 1)
        handed = passing.events("project_check_handed_back")
        self.assertEqual(len(handed), 1, handed)
        self.assertTrue(handed[0]["merged"])
        self.assertIn("a check failed after the merge", a.get("merge_note", ""))
        self.assertTrue([c for c in passing.calls()
                         if "a check failed after the merge" in json.dumps(c, ensure_ascii=False)],
                        "the builder was started again with the merge note")
        self.assertEqual(sorted(passing.files_on_main()), ["README.md", "app.txt", "fixed.txt", "other.txt"])

        # A check that runs out of time after the merge gives no result: the Run fails, naming the time, and the
        # builder is not started again.
        timing_out = self.scenario("sh -c 'if test -f other.txt; then sleep 30; fi; test -f app.txt'",
                                   {"implementer": first_builder(), "reviewer": passing_review()})
        a = timing_out.result
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertRegex(a["reason"], r"ran \d+ seconds and had not finished")
        self.assertIn(f"ran {TIMEOUT_SECONDS} seconds", a["reason"])
        self.assertNotIn("merge_rounds", a)
        self.assertEqual(timing_out.events("project_check_handed_back"), [])
        self.assertEqual({c["role"] for c in timing_out.calls()}, {"implementer", "reviewer"})
        self.assertFalse([c for c in timing_out.calls() if "Kernel note" in json.dumps(c, ensure_ascii=False)],
                         "the builder was not handed the work back")
        self.assertNotIn("app.txt", timing_out.files_on_main())


if __name__ == "__main__":
    unittest.main()
