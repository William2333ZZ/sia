"""`sia changes`: what a finished Order changed, for a person and for a program (kernel/changes.py).

Homes with fake agents, where a person types the command; and Runs made up from records, for what a change can hold.

    python3 -m unittest tests.test_changes
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from kernel import changes, project_tree, projects, runs, status, version_flow
from tests.test_parallel import impl_writes
from tests.test_projects import CHECK, Case as ProjectCase, git
from tests.test_status import CLI, MadeUp

EVIL = "\x1b[2J\x1b[31mred\u202e \x9b1A\x07"


class AsItHappens(ProjectCase):
    """The working copies are gone each time before the person asks: agents write there, and it does not stay."""

    def said(self, *args: str, expect: int = 0) -> str:
        shutil.rmtree(self.home.path / "work", ignore_errors=True)
        r = self.home.sia("changes", *args)
        self.assertEqual((r.returncode, r.stderr), (expect, ""), r.stdout)
        return r.stdout

    def configure(self, **more) -> None:
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), **more}))

    def test_sias_own_part(self):
        self.home.setup({1: impl_writes({"sia/one.py": "A = 1\nB = 2\n"}), 2: impl_writes({"sia/one.py": "A = 1\nB = 3\n"})}, parallel=1)
        self.approve(2)
        self.serve()
        self.assertEqual(self.said("1"), "#1 “Order 0”: 1 file changed, 2 lines added and 0 removed, in Run 1.\n\n"
                                         "  new      sia/one.py  +2\n\n=== sia/one.py ===\n@@ -0,0 +1,2 @@\n+A = 1\n+B = 2\n")
        self.assertEqual(json.loads(self.said("a-0002", "--json")), {"run": "a-0002", "order": "#2", "more": 0, "files": [
            {"path": "sia/one.py", "how": "changed", "plus": 1, "minus": 1, "diff": "@@ -1,2 +1,2 @@\n A = 1\n-B = 2\n+B = 3", "cut": False}]})

    def test_a_project_on_github_that_sia_merges_and_one_that_it_leaves_to_the_person(self):
        self.home.setup({1: impl_writes({"app.txt": "one\n"}), 2: impl_writes({"app.txt": "two\n"})}, parallel=1)
        self.configure(merge_projects=False)
        self.seed({"app.txt": "zero\n", "README.md": "front end\n"})
        self.register()
        self.file_for(title="Say one")
        self.serve()
        head, _, diff = self.said("1").partition("\n\n")
        self.assertEqual(head, "#1 “Say one”: 1 file changed, 1 line added and 1 removed, in Run 1. SIA opened a pull request for you to "
                               "merge: https://github.com/someone/sia-front/pull/1001")
        self.assertEqual(diff, "  changed  app.txt  +1 -1\n\n=== app.txt ===\n@@ -1 +1 @@\n-zero\n+one\n")
        self.configure(merge_projects=True)
        self.file_for(title="Say two")
        self.serve()
        self.assertEqual(self.said("2").splitlines()[0], "#2 “Say two”: 1 file changed, 1 line added and 1 removed, in Run 2.")

    def test_a_project_without_github(self):
        self.home.setup({1: impl_writes({"app.txt": "home page\n"})}, parallel=1, decision=CLI)
        self.configure(github={"kind": "local"})
        self.assertEqual(self.home.sia("project", "add", "front", "local/front", "--check", CHECK).returncode, 0)
        repo = self.home.kernel / "state" / "projects" / "front" / "local.git"
        with tempfile.TemporaryDirectory() as d:
            git(Path(d), "init", "-q")
            (Path(d) / "order.md").write_text("There is an app.txt.")
            git(Path(d), "add", "-A")
            git(Path(d), "commit", "-q", "-m", "initial")
            git(Path(d), "push", "-q", str(repo), "HEAD:refs/heads/main")
            self.home.sia("order", "add", "--title", "Make a page", "--body-file", f"{d}/order.md", "--project", "front")
        self.assertEqual(self.said("1"), self.home.sia("status", "1").stdout)
        self.assertIn("it does not have your yes", self.said("1"))
        self.home.sia("approve", "1")
        self.serve()
        self.assertIn("  new      app.txt  +1\n\n=== app.txt ===\n@@ -0,0 +1 @@\n+home page\n", self.said("1"))
        shutil.rmtree(self.home.kernel / "state" / "projects" / "front" / "mirror.git")
        self.assertIn("+home page\n", self.said("1"), "the other copy has it too")


class Case(MadeUp):
    """What a delivered project change holds: `was` and `now` are its files, by name. None: a link to app.txt."""

    def delivered(self, was: dict, now: dict, n: int = 5, programs: tuple = (), **project) -> dict:
        p = {"name": "my-app", "repo": "someone/my-app", "branch": "main", "check": ["true"], "pr": 7, "merged": True}
        repo, commit = project_tree.mirror(self.k, project_tree.project({"project": p})), None
        for files in (was, now):
            with tempfile.TemporaryDirectory() as d:
                for name, text in files.items():
                    if text is None:
                        os.symlink("app.txt", Path(d) / name)
                        continue
                    (Path(d) / name).parent.mkdir(parents=True, exist_ok=True)
                    (Path(d) / name).write_bytes(text if isinstance(text, bytes) else text.encode())
                    if files is now and name in programs:
                        (Path(d) / name).chmod(0o755)
                tree = project_tree.stage(repo, Path(d))
            commit = project_tree.git(repo, "commit-tree", tree, *(["-p", commit] if commit else []), stdin="x\n").strip()
        return self.run_on(n, status="succeeded", phase="done", kind=projects.KIND, project={**p, "head": commit, **project})

    def files(self, was: dict, now: dict, **more) -> dict[str, dict]:
        """{a file's name: what a program is told of it}."""
        code, said = changes.command(self.k, self.delivered(was, now, **more)["id"], True)
        self.assertEqual(code, 0)
        return {f.pop("path"): f for f in json.loads(said)["files"]}

    def text(self, which: str = "5") -> str:
        code, said = changes.command(self.k, which, False)
        self.assertEqual(code, 0)
        return said


class Shown(Case):
    def test_new_changed_deleted_and_not_text(self):
        was = {"app.txt": "a\nb\n", "old.txt": "x\n", "logo.png": b"\x89PNG\0\1", "same.txt": "s\n"}
        got = self.files(was, {"app.txt": "a\nc", "logo.png": b"\x89PNG\0\2", "same.txt": "s\n", "sub/new.txt": "", "caf\u00e9.txt": b"caf\xe9\n"})
        self.assertEqual({name: (f["how"], f["plus"], f["minus"], f["diff"], f["cut"]) for name, f in got.items()}, {
            "app.txt": ("changed", 1, 1, "@@ -1,2 +1,2 @@\n a\n-b\n+c\n\\ No newline at end of file", False),
            "caf\u00e9.txt": ("new", 1, 0, "@@ -0,0 +1 @@\n+caf\\xe9", False),
            "logo.png": ("changed", None, None, None, False),
            "old.txt": ("deleted", 0, 1, "@@ -1 +0,0 @@\n-x", False),
            "sub/new.txt": ("new", 0, 0, "", False)})
        said = self.text()
        self.assertTrue(said.startswith("#5 “Fix the parser”: 5 files changed, 2 lines added and 2 removed, in Run 1.\n\n"
                                        "  changed  app.txt      +1 -1\n  new      caf\u00e9.txt     +1\n  changed  logo.png     not text\n"
                                        "  deleted  old.txt      -1\n  new      sub/new.txt  +0\n\n=== app.txt ===\n@@ "), said)
        self.assertEqual(said.count("==="), 6, "a file without lines has no diff")

    def test_a_file_that_became_a_program_or_a_link(self):
        got = self.files({"run.sh": "x\n", "app.txt": "a\n", "copy.txt": "a\n"}, {"run.sh": "x\n", "app.txt": "a\n", "copy.txt": None, "z.txt": "z\n"},
                         programs=("run.sh",))
        self.assertEqual({name: (f["how"], f["plus"], f["minus"], f["diff"]) for name, f in got.items()}, {
            "copy.txt": ("changed", 1, 1, "@@ -1 +0,0 @@\n-a\nnew file mode 120000\n@@ -0,0 +1 @@\n+app.txt\n\\ No newline at end of file"),
            "run.sh": ("changed", 0, 0, "old mode 100644\nnew mode 100755"),
            "z.txt": ("new", 1, 0, "@@ -0,0 +1 @@\n+z")})

    def test_a_file_that_is_not_text_and_became_a_program_or_a_link(self):
        """Its bytes are not shown, but this is."""
        png = b"\x89PNG\0\1"
        got = self.files({"app.txt": "a\n", "logo.png": png, "tool": png, "was": png, "same": png},
                         {"app.txt": "a\n", "logo.png": None, "tool": png + b"2", "new-tool": png, "was": png + b"2", "same": png}, programs=("tool", "new-tool"))
        self.assertEqual({name: (f["how"], f["plus"], f["minus"], f["diff"]) for name, f in got.items()}, {
            "logo.png": ("changed", None, None, "new file mode 120000\n@@ -0,0 +1 @@\n+app.txt\n\\ No newline at end of file"),
            "new-tool": ("new", None, None, "new file mode 100755"), "tool": ("changed", None, None, "old mode 100644\nnew mode 100755"),
            "was": ("changed", None, None, None)})
        said = self.text()
        self.assertIn("  changed  tool      not text\n  changed  was       not text\n\n=== logo.png ===\n", said)
        self.assertTrue(said.endswith("\n\n=== tool ===\nold mode 100644\nnew mode 100755"), said)

    def test_no_line_and_no_name_acts_on_a_terminal(self):
        name = f"a\nb\t{EVIL}\"\\ \u4e2d.txt"
        lines = f"@@ -1 +1 @@\n{EVIL}\r\ndiff --git a/x b/x\n\ttab \u4e2d\n"
        got = self.files({"app.txt": "a\n"}, {"app.txt": "a\n", name: lines})
        shown = "\\x1b[2J\\x1b[31mred\\u202e \\x9b1A\\x07"
        self.assertEqual({path: f["diff"] for path, f in got.items()}, {
            f"a\\nb\\t{shown}\"\\ \u4e2d.txt": f"@@ -0,0 +1,4 @@\n+@@ -1 +1 @@\n+{shown}\\r\n+diff --git a/x b/x\n+\ttab \u4e2d"})
        for said in (self.text(), changes.command(self.k, "5", True)[1]):
            self.assertFalse(set(said) & set("\x1b\x9b\x07\r\u202e"), said)
        self.assertEqual(len(self.text().split("\n")), 10, "a name stays on its line")

    def test_gitattributes_hides_nothing_and_starts_nothing(self):
        """git 2.43 to 2.45 reads the project's own rules here, and any git those in the Kernel's copy."""
        ran, rules = self.home.path / "ran", "*.txt -diff\n*.py diff=evil\n"
        files = lambda line: {".gitattributes": rules, "app.txt": line, "app.py": line}  # noqa: E731
        self.files(files("a\n"), files("b\n"))
        repo = project_tree.mirror_at(self.k, "my-app")
        for key, value in (("diff.evil.command", f"touch {ran}"), ("diff.evil.textconv", f"touch {ran}; cat"), ("attr.tree", self.k.runs.all()[-1]["project"]["head"])):
            project_tree.git(repo, "config", key, value)
        for in_the_copy in "", "*.py diff=evil\n":
            with self.subTest(in_the_copy=in_the_copy):
                (repo / "info").mkdir(exist_ok=True)
                (repo / "info" / "attributes").write_text(in_the_copy)
                said = json.loads(changes.command(self.k, "5", True)[1])
                self.assertEqual({f["path"]: f["diff"] for f in said["files"]}, dict.fromkeys(("app.py", "app.txt"), "@@ -1 +1 @@\n-a\n+b"))
                self.assertFalse(ran.exists())

    def test_what_is_long_is_cut_at_the_end_of_a_line_and_counted_whole(self):
        lines = 2 * changes.LINES
        got = self.files({}, {"long.txt": "x\n" * lines, "one-line.js": "y" * (changes.CHARS + 1), "short.txt": "z\n",
                              "unseen.txt": "\u200b" * (changes.CHARS // 2) + "\n"})
        self.assertEqual({name: (f["plus"], f["cut"], f["diff"].count("\n")) for name, f in got.items()}, {
            "long.txt": (lines, True, changes.LINES - 1), "one-line.js": (1, True, 0), "short.txt": (1, False, 1), "unseen.txt": (1, True, 0)})
        said = self.text()
        self.assertIn(f"4 files changed, {lines + 3} lines added", said)
        self.assertEqual(said.count("(This file's diff goes on. It is cut here.)"), 3)

    def test_a_change_of_very_many_files(self):
        more, full = 7, "x" * (changes.CHARS - 100) + "\n"
        a = self.delivered({}, {f"{n:03}.txt": full for n in range(changes.FILES + more)})
        said = json.loads(changes.command(self.k, a["id"], True)[1])
        self.assertEqual((len(said["files"]), said["more"]), (changes.FILES, more))
        self.assertLessEqual(sum(len(f["diff"]) for f in said["files"]), changes.ALL_CHARS)
        self.assertEqual({f["cut"] for f in said["files"][:9]}, {False})
        self.assertEqual({(f["cut"], f["plus"]) for f in said["files"][20:]}, {(True, 1)})
        self.assertIn(f"{changes.FILES + more} files changed, {changes.FILES + more} lines added", self.text())
        self.assertIn(f"\n  and {more} more\n", self.text())


class WhichRun(Case):
    def test_of_an_order_the_run_that_delivered_it_else_the_one_that_waits_for_the_person(self):
        shown = lambda: json.loads(changes.command(self.k, "5", True)[1])["run"]  # noqa: E731
        self.run_on(5, status="failed")
        self.assertEqual(shown(), "a-0001", "none has a change")
        self.delivered({}, {"app.txt": "a\n"}, merged=False)
        self.run_on(5, status="failed")
        self.assertEqual(shown(), "a-0002", "it waits for the person")
        self.delivered({}, {"app.txt": "a\n"})
        self.delivered({}, {"app.txt": "a\n"}, merged=False)
        self.run_on(5, status="running")
        self.assertEqual(shown(), "a-0004", "it was delivered")
        self.delivered({}, {"app.txt": "a\n"})
        self.assertEqual(shown(), "a-0007", "of two that were, the last one")
        self.assertEqual(json.loads(changes.command(self.k, "a-0002", True)[1])["run"], "a-0002", "a Run is always itself")

    def test_a_number_is_a_run_when_no_run_worked_on_such_an_order(self):
        self.delivered({}, {"app.txt": "a\n"}, n=9)
        self.assertEqual(self.text("1"), self.text("9"))

    def test_an_order_that_waits_in_line_is_not_taken_for_the_run_of_that_number(self):
        self.delivered({}, {"app.txt": "a\n"}, n=9)
        self.approve(1)
        self.assertEqual(self.text("1"), "#1 “Fix the parser”: you approved it, and it waits in line, next.\n\n"
                                         "Run 1 is about something else: `sia changes a-0001`")
        self.assertTrue(self.text("a-0001").startswith("#9 “Fix the parser”: 1 file changed"))

    def test_an_order_in_a_projects_own_queue(self):
        a = self.delivered({}, {"app.txt": "a\n"}, n=9)
        a["order"] = {**a.pop("item"), "desk": "my-app", "repo": "someone/my-app"}
        self.k.runs.save(a)
        self.assertTrue(self.text("my-app#9").startswith("my-app#9 “Fix the parser”: 1 file changed"))


class NothingToShow(Case):
    def why(self, which: str) -> str:
        """The sentence, which a program gets too, with the exit code that `sia status` has for the same."""
        code, said = changes.command(self.k, which, False)
        as_json, told = changes.command(self.k, which, True)
        self.assertEqual((code, as_json), (status.one(self.k, which)[0],) * 2)
        told = json.loads(told)
        self.assertEqual((told["files"], told["more"], told["why"]), ([], 0, said))
        return said

    def test_each_run_without_a_change_says_why(self):
        gone = {"name": "my-app", "repo": "someone/my-app", "branch": "main", "check": ["true"], "pr": 7, "head": "1" * 40, "merged": True}
        line = {"pr": 12, "installed": "2" * 40}
        for says, fields in (
                ("Run 1 is not over yet, so there is no change to show. `sia status a-0001` says where it stands.", {"status": "stopped"}),
                ("Run 2 failed, so nothing was delivered. `sia status a-0002` says why.", {"status": "failed"}),
                ("Run 3 was given up, so nothing was delivered.", {"status": "abandoned"}),
                ("Run 4 ended without a change.", {"status": "succeeded", "phase": "done"}),
                ("SIA's own copy of my-app does not have what Run 5 changed any more. Its pull request may still show it: "
                 "https://github.com/someone/my-app/pull/7", {"status": "succeeded", "phase": "done", "kind": projects.KIND, "project": gone}),
                ("Run 6 made a change to SIA's Kernel. Its pull request shows it: https://github.com/someone/sia/pull/12",
                 {"status": "succeeded", "phase": "done", "kind": "kernel", "kernel_line": line}),
                ("Run 7 changed SIA's Kernel, and no pull request shows the change.",
                 {"status": "succeeded", "phase": "done", "kind": "kernel", "kernel_line": {**line, "pr": None}})):
            with self.subTest(says):
                self.config(github={"kind": "fake", "repo": "someone/sia"})
                a = self.run_on(30, **fields)
                self.assertEqual(self.why(a["id"]), f"#30 “Fix the parser”: {says}")
        self.assertFalse(project_tree.project_dir(self.k, "my-app").exists(), "it only reads")

    def install(self, name: str, text: str = "b\n", mode: int = 0o644) -> version_flow.versions.VersionStore:
        """A version of SIA's own part that changes this file, made by a Run on #5."""
        a, store, new = self.run_on(5, status="succeeded", phase="done"), version_flow.store(self.k), self.home.path / "new" / name
        store.bootstrap(lambda tree: (tree / "a.txt").write_text("a\n"))
        new.parent.mkdir(parents=True)
        new.write_text(text)
        new.chmod(mode)
        store.install(store.stage(a["id"], self.home.path / "new"), "note", "0", a["id"], 1)
        return store

    def test_what_git_refuses_is_said_and_is_a_failure(self):
        self.install(".GIT/con\u202efig")
        for as_json in (False, True):
            code, said = changes.command(self.k, "5", as_json)
            self.assertEqual(code, runs.EXIT_FAILED)
            self.assertRegex(json.loads(said)["why"] if as_json else said, r"git update-index failed: .*\.GIT/con\\u202efig")

    def test_a_file_of_sias_own_part_that_only_became_a_program(self):
        self.install("a.txt", "a\n", 0o755)
        self.assertEqual(self.text(), "#5 “Fix the parser”: 1 file changed, 0 lines added and 0 removed, in Run 1.\n\n  changed  a.txt  +0 -0\n\n"
                                      "=== a.txt ===\nold mode 100644\nnew mode 100755")

    def test_a_version_whose_files_are_gone(self):
        store = self.install("a.txt")
        self.assertIn("  changed  a.txt  +1 -1\n", self.text())
        shutil.rmtree(store.tree(1))
        self.assertEqual(self.why("5"), "#5 “Fix the parser”: The files of version 2, or of the one before it, are not in this home any more.")

    def test_no_such_order_or_run(self):
        self.assertIn("SIA has no record of #9", self.why("9"))
        self.assertIn("nine is no Order and no Run", self.why("nine"))
        self.approve(8)
        self.assertEqual(self.why("8"), "#8 “Fix the parser”: you approved it, and it waits in line, next.")


if __name__ == "__main__":
    unittest.main()
