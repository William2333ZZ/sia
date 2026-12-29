"""What a new Run on an Order gets of the one that failed at it (review_copy.last_try, ADR-0051).

The folders are made by hand, and no Run begins. A whole one, with both stations in the sandbox, is in
tests/test_orchestration.py (ReturnForFixes). Rerun with one command: python3 -m unittest tests.test_last_try -v
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from kernel import order_drafts, projects, review_copy, workflow_host

REPO = Path(__file__).resolve().parent.parent

COPY = {"kernel": "review_copy", "ok": True}
FAIL = {"role": "reviewer", "result": {"verdict": "fail", "report": "The list is printed in the old order."}}


class LastTry(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.root)]))
        self.every, self.events = [], []
        self.k = types.SimpleNamespace(
            kernel_dir=self.root / "kernel", runs=types.SimpleNamespace(all=lambda: self.every),
            record=types.SimpleNamespace(event=lambda kind, run, **fields: self.events.append((kind, run, fields))))

    def run_of(self, number: int, change=None, status="failed", of=7, history=(COPY, FAIL), **fields) -> dict:
        """A Run whose work copy began with the same files as every other one here. change: what its builder did to it."""
        a = {"id": f"a-{number:04d}", "number": number, "status": status, "phase": "work", "history": list(history),
             "reason": "Review did not pass the change: the old order.", "item": {"number": of, "title": "t", "body": "b"},
             "workspace": str(self.root / "work" / f"a-{number:04d}"), **fields}
        impl = Path(a["workspace"]) / "impl"
        (impl.parent / "review").mkdir(parents=True)
        (impl / "docs").mkdir(parents=True)
        (impl / "list.py").write_text("".join(f"line {i}\n" for i in range(20)))
        (impl / "docs" / "old.md").write_text("old\n")
        (impl / "picture.bin").write_bytes(bytes(range(256)))
        review_copy.ensure_workspace(self.k, a)
        if change:
            change(impl)
        self.every.append(a)
        return a

    @staticmethod
    def new_order(impl: Path) -> None:
        (impl / "list.py").write_text("".join(f"line {i}\n" for i in range(19)) + "the last line\n")
        (impl / "docs" / "old.md").unlink()
        (impl / "docs" / "été.md").write_text("new\n")
        (impl / "picture.bin").write_bytes(bytes(reversed(range(256))))
        (impl / "start.sh").write_text("#!/bin/sh\n")
        (impl / "start.sh").chmod(0o755)
        (impl / ".sia").mkdir()
        (impl / ".sia" / "result.json").write_text("{}")

    @staticmethod
    def shop(repo="someone/shop") -> dict:
        """Order 7 in a project's own queue."""
        return {"desk": "shop", "repo": repo, "number": 7, "title": "t", "body": "b"}

    def begins(self, number: int = 9, **fields) -> dict:
        a = self.run_of(number, status="running", history=(), **fields)
        review_copy.last_try(self.k, a)
        return a

    def left(self, a: dict) -> list[str]:
        folder = Path(a["workspace"]) / "last-try"
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []

    def test_the_change_goes_in_with_git_apply_on_files_that_moved_on(self):
        old = self.run_of(3, self.new_order)
        a = self.begins()
        self.assertEqual(self.left(a), ["change.patch", "review.md"])
        self.assertEqual(a["last_try"], {"run": 3, "why": old["reason"]})
        impl, made = Path(a["workspace"]) / "impl", Path(old["workspace"]) / "impl"
        self.assertEqual((impl.parent / "last-try" / "review.md").read_text(), "Verdict: fail\n\nThe list is printed in the old order.\n")
        with open(impl / "list.py", "r+") as f:  # somebody else's change since then
            text = f.read().replace("line 1\n", "line one\n")
            f.seek(0)
            f.write(text)
        subprocess.run(["git", "apply", "--reject", "../last-try/change.patch"], cwd=impl, check=True, capture_output=True)
        self.assertEqual((impl / "list.py").read_text(), (made / "list.py").read_text().replace("line 1\n", "line one\n"))
        self.assertEqual((impl / "picture.bin").read_bytes(), (made / "picture.bin").read_bytes())
        self.assertEqual([p.name for p in (impl / "docs").iterdir()], ["été.md"])
        self.assertTrue(os.access(impl / "start.sh", os.X_OK))
        self.assertFalse((impl / ".sia").exists())
        self.assertFalse(list((self.k.kernel_dir / "state" / "tmp").iterdir()))

    def test_a_file_that_was_moved_comes_in_whole_where_its_old_place_is_gone(self):
        self.run_of(3, lambda impl: (impl / "docs" / "old.md").rename(impl / "docs" / "new.md"))
        impl = Path(self.begins()["workspace"]) / "impl"
        (impl / "docs" / "old.md").unlink()  # somebody else took it away
        put_in = subprocess.run(["git", "apply", "--reject", "../last-try/change.patch"], cwd=impl, capture_output=True, text=True)
        self.assertEqual({p.name: p.read_text() for p in (impl / "docs").iterdir()}, {"new.md": "old\n"})
        self.assertIn("docs/old.md", put_in.stderr, "it names what does not fit")

    def test_it_is_the_newest_failed_one_of_that_order_that_review_judged(self):
        self.run_of(1, self.new_order)
        self.run_of(2, lambda impl: (impl / "second.txt").write_text("2\n"),
                    history=[COPY, FAIL, {"role": "reviewer", "result": {"verdict": "pass", "report": "Good now."}},
                             {"role": "reviewer", "result": {"done": True}}, COPY]
                    ).update(phase="check", check={"workspace": str(self.root)})  # it failed at the check of the new version
        self.run_of(3, self.new_order, history=())  # its program stopped before Review
        self.run_of(8, self.new_order, history=[FAIL])  # that was Review's word on its plan, before there was a change
        self.run_of(4, self.new_order, status="abandoned")  # a person gave it up
        self.run_of(5, self.new_order, of=8)
        self.run_of(6, self.new_order, item=None, order=self.shop())
        a = self.begins()
        self.assertEqual(a["last_try"]["run"], 2)
        folder = Path(a["workspace"]) / "last-try"
        self.assertIn("+++ b/second.txt", (folder / "change.patch").read_text())
        self.assertNotIn("list.py", (folder / "change.patch").read_text())
        self.assertEqual((folder / "review.md").read_text(), "Verdict: pass\n\nGood now.\n")

    def test_a_project_that_is_connected_with_another_repository_has_other_orders(self):
        self.run_of(3, self.new_order, item=None, order=self.shop(), kind=projects.KIND)
        a = self.begins(item=None, order=self.shop(repo="someone/shop-2"), kind=projects.KIND)
        self.assertEqual((self.left(a), a.get("last_try"), self.events), ([], None, []))

    def test_an_order_of_sia_s_own_queue_that_is_for_another_project_now_gets_nothing_of_the_first(self):
        shop = {"name": "shop", "repo": "someone/shop"}
        self.run_of(3, self.new_order, project=shop, kind=projects.KIND)
        for n, other in enumerate(({**shop, "repo": "someone/shop-2"}, {**shop, "name": "shop-next"}, None)):
            with self.subTest(other):
                a = self.begins(10 + n, project=other, kind=projects.KIND)
                self.assertEqual((self.left(a), a.get("last_try"), self.events), ([], None, []))
        self.assertEqual(self.begins(20, project=shop, kind=projects.KIND)["last_try"]["run"], 3)

    def test_an_order_that_was_done_since_then_and_is_open_again_gets_nothing(self):
        self.run_of(3, self.new_order)
        self.run_of(4, self.new_order, status="succeeded")
        a = self.begins()
        self.assertEqual((self.left(a), a.get("last_try"), self.events), ([], None, []))

    def test_a_change_that_another_version_overtook_is_left_out(self):
        """It was brought onto that version, so it can take out what came with it. The new Run begins after that, and the check before the
        swap asks a Run only about what came in while it worked."""
        self.run_of(3, self.new_order, first_base=4)
        a = self.begins()
        self.assertEqual((self.left(a), a.get("last_try")), ([], None))
        (kind, _, fields), = self.events
        self.assertEqual(kind, "last_try_left_out")
        self.assertIn("another version came in while a-0003 worked", fields["reason"])

    def test_a_run_of_a_project_leaves_out_what_its_change_leaves_out(self):
        def change(impl: Path) -> None:
            (impl / ".gitignore").write_text("*.log\n")
            (impl / "page.html").write_text("<p>\n")
            (impl / "server.log").write_text("started\n")
        shop = {"item": None, "order": self.shop(), "kind": projects.KIND}
        self.run_of(3, change, **shop)
        patch = (Path(self.begins(**shop)["workspace"]) / "last-try" / "change.patch").read_text()
        self.assertIn("+++ b/page.html", patch)
        self.assertNotIn("server.log", patch)

    def test_a_run_that_begins_once_more_gets_the_same(self):
        self.run_of(3, self.new_order)
        a = self.begins()
        patch = Path(a["workspace"]) / "last-try" / "change.patch"
        first, given = patch.read_bytes(), a["last_try"]
        patch.write_text("half of it")
        review_copy.last_try(self.k, a)
        self.assertEqual((patch.read_bytes(), a["last_try"]), (first, given))
        shutil.rmtree(Path(self.every[0]["workspace"]))
        review_copy.last_try(self.k, a)
        self.assertEqual((self.left(a), a.get("last_try")), ([], None), "and nothing once the failed one's files are gone")

    def test_what_the_person_answered_goes_along_while_the_text_of_the_order_is_the_same(self):
        said = [{"role": "implementer", "question": "Which order?", "answer": "By date."}]
        old = self.run_of(3, self.new_order, answers=said)
        self.assertEqual(self.begins()["answers"], said)
        other = self.begins(10, item={"number": 7, "title": "t", "body": "Sort them by name."})
        self.assertEqual((other.get("answers"), other["last_try"]["run"]), (None, 3))
        shutil.rmtree(old["workspace"])
        self.assertEqual(self.begins(11)["answers"], said, "also when nothing of the change can be handed on")

    def test_a_run_that_is_further_keeps_what_it_has(self):
        self.run_of(3, self.new_order, answers=[{"role": "implementer", "question": "Which order?", "answer": "By date."}])
        for further in ({"history": [{"role": "implementer", "result": {}}]}, {"merge_note": "They do not merge."}, {"phase": "check", "check": {}},
                        {"item": None}):
            with self.subTest(further):
                a = {**self.run_of(9 + len(self.every), status="running", history=()), **further}
                review_copy.last_try(self.k, a)
                self.assertEqual((self.left(a), a.get("last_try"), a.get("answers"), self.events), ([], None, None, []))

    def test_a_first_run_gets_nothing(self):
        a = self.begins()
        self.assertEqual((self.left(a), a.get("last_try"), self.events), ([], None, []))
        said = [{"role": "implementer", "question": "Which order?", "answer": "By date."}]
        self.run_of(3, self.new_order, answers=said, item={"number": 7, "title": "Another one, from before SIA was on GitHub", "body": "b"})
        a = self.begins(10)
        self.assertEqual((self.left(a), a.get("last_try"), a.get("answers"), self.events), ([], None, None, []))

    def test_what_cannot_be_handed_on_is_said_and_stops_nothing(self):
        def gone(old: dict) -> None:
            shutil.rmtree(Path(old["workspace"]) / "impl")

        def without_baseline(old: dict) -> None:
            shutil.rmtree(review_copy.baseline_dir(self.k, old))
        for n, (spoil, change, why) in enumerate((
                (gone, self.new_order, "impl area is no longer the directory"), (without_baseline, self.new_order, "No such file"),
                (lambda old: None, None, "has 0 bytes"),
                (lambda old: None, lambda impl: (impl / "long.txt").write_text("x\n" * 3000), "bytes"))):
            with self.subTest(why), mock.patch.object(review_copy, "MAX_LAST_CHANGE", 5000):
                self.every.clear()
                self.events.clear()
                spoil(self.run_of(10 * n + 1, change))
                a = self.begins(10 * n + 2)
                self.assertEqual((self.left(a), a.get("last_try")), ([], None))
                (kind, run, fields), = self.events
                self.assertEqual((kind, run), ("last_try_left_out", a["id"]))
                self.assertIn(why, fields["reason"])
                self.assertFalse([p for p in (self.k.kernel_dir / "state" / "tmp").glob("*")])

    def test_what_cannot_be_put_on_record_is_not_handed_on_either(self):
        self.run_of(3, self.new_order)
        with mock.patch.object(self.k.record, "event", side_effect=[OSError("no space left"), None]):
            a = self.begins()
        self.assertEqual((self.left(a), a.get("last_try")), ([], None))


class TheNoteReachesBothStations(unittest.TestCase):
    """The default Line shows no station the section for programs at the end of an Order that SIA drafted itself (sia/kickoff.py, split_order).
    The Kernel's note comes after that section, so it needs a heading of its own."""

    TOLD = ("import json, sys\nfrom sia import kickoff\n"
            "print(json.dumps([[kickoff.builder(x), kickoff.reviewer(x), kickoff.with_json_copy('New words.', x)] for x in json.load(sys.stdin)]))")

    def test_of_a_failed_try_and_of_changes_that_do_not_merge(self):
        drafted = order_drafts.body({"title": "t", "deliverable": "d", "acceptance": ["a"]}, "a-0009")
        why = "Both changed list.py."
        runs = [{"id": "a-0010", "request": "#7 t", "item": {"number": 7, "title": "t", "body": body}, "history": [], **note}
                for body in ("Newest first.", drafted) for note in ({"merge_note": why}, {"last_try": {"run": 3, "why": why}})]
        items = [workflow_host.orchestrator_input(a)["item"] for a in runs]
        r = subprocess.run([sys.executable, "-c", self.TOLD], cwd=REPO, input=json.dumps(items), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([[why in text for text in told] for told in json.loads(r.stdout)], [[True, True, False]] * 4)  # an amended Order leaves it out


if __name__ == "__main__":
    unittest.main()
