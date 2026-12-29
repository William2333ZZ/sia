"""A person's folder as it is: a project also where SIA's own Orders are on GitHub, and nothing of it goes there; and one without tests.

Fake agents in throwaway homes, real git, a fake GitHub. One command reruns it: python3 -m unittest tests.test_any_folder -v
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from kernel import desks, keeper, order_ops, picking, workflow_host
from kernel.supervisor import Kernel
from tests.test_onboard import Case
from tests.test_parallel import impl_writes, reviewer_note
from tests.test_projects import CHECK


class BesideGitHub(Case):
    def folder(self, implementers=None, reviewers=None) -> Path:
        """A project's folder with one commit. The home's own Orders are on GitHub, and pull requests there are left for the person."""
        self.home.setup(implementers or {}, reviewers, parallel=1)
        self.settings(lambda raw: raw.update(merge_projects=False))
        return self.workdir(self.home.path / "front", {"README.md": "front end\n"})

    def settings(self, change) -> None:
        raw = self.raw()
        change(raw)
        (self.home.kernel / "config.json").write_text(json.dumps(raw))

    def sia(self, *args: str, expect: int = 0, **how) -> str:
        r = self.home.sia(*args, **how)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout

    def on_github(self) -> dict[str, str]:
        """Each repository there, with all that is in it."""
        return {str(p): p.read_text() for p in self.home.kernel.rglob("fake-github.json")}

    def order(self, *to: str, expect: int = 0) -> str:
        body = self.home.path / "body.md"
        body.write_text("Acceptance: there is app.txt.")
        return self.sia("order", "add", *to, "--title", "make the home page", "--body-file", str(body), expect=expect)

    def told_to_sias_own(self) -> str:
        """All that SIA's agents read before they write on SIA's own Orders, which are on GitHub: the one that picks work, the keeper and the triage."""
        k, out = Kernel(self.home.path), Path(tempfile.mkdtemp(dir=self.home.path))
        picking._write_materials(k, {"id": "a-0099", "number": 99, "kind": picking.KIND, "workspace": str(out)}, [], k.runs.all(), {}, None, "")
        failing = keeper.Look({"fake": tuple(a["number"] for a in k.runs.all())}, (), ())
        keeper.write_materials(k, k.config.checked(), keeper._facts(k), failing, out / "keeper")
        texts = {p.relative_to(out): p.read_text() for p in out.rglob("*.md") if p.name != "policy.md"}
        self.assertEqual(len(texts), 10, list(texts))
        return "\n".join([workflow_host.triage_landscape(desks.sia(k), None)[0], *texts.values()])

    def test_an_order_goes_from_the_folder_into_the_folder_and_github_hears_nothing(self):
        review = reviewer_note(1)
        review["turns"].insert(1, {"result": {"file_issue": {"title": "the footer is missing", "body": "Acceptance: there is a footer."}}})
        work, before = self.folder({1: impl_writes({"app.txt": "home page\n"})}, {1: review}), self.on_github()
        said = self.onboard(str(work), "--check", CHECK)
        self.assertIn("Its Orders are kept on this computer, and not on GitHub. The first one is front#1", said)
        self.assertNotIn("can be reached", said)
        self.assertIn("Opened: front#1.", self.order("--project", "front"))
        self.assertIn("front#1  open  make the home page", self.sia("order", "list"))
        self.assertIn("sia approve front#1", self.sia("status"))
        self.assertIn('front#1 approved and locked: "make the home page" for front.', self.sia("approve", "front#1"))
        self.sia("serve", "--until-idle", timeout=300)
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertIn("sia project bring front", self.sia("status"))
        self.assertNotIn("PR #", self.sia("status"))
        self.assertIn("app.txt", self.sia("changes", "front#1"))
        self.sia("project", "bring", "front")
        self.assertEqual((work / "app.txt").read_text(), "home page\n")
        self.assertIn("front#2  open  the footer is missing", self.sia("order", "list"))
        self.assertEqual(self.on_github(), before)
        record = self.home.kernel / "state/attempts/a-0001.json"
        for ended, status in ((True, "succeeded"), (True, "failed"), (False, "stopped"), (False, "waiting"), (False, "running")):
            theirs = {**a, "status": status, "reason": "front lacks its app.txt", **({} if ended else {"phase": "implementing", "stop_kind": "person"})}
            record.write_text(json.dumps(theirs))
            sias = {**theirs, "id": "a-0002", "number": 2, "request": "a thing of its own", "reason": "it lacks something",
                    "item": {**a["order"], "number": 7, "title": "a thing of its own"}, "order": None, "project": None, "workspace": "/none"}
            record.with_name("a-0002.json").write_text(json.dumps(sias))
            with self.subTest(status=status):
                told = self.told_to_sias_own()
                self.assertIn("a thing of its own", told)
                for word in ("front", "make the home page", "app.txt", "footer"):
                    self.assertNotIn(word, told)
        record.with_name("a-0002.json").write_text(json.dumps({**sias, "item": None}))  # as after `sia run "a thing of its own"`
        self.assertIn("a thing of its own", self.told_to_sias_own())

    def test_what_was_filed_before_the_homes_orders_went_to_github_does_not_reach_it(self):
        """Until then a folder's Orders were in the same queue as SIA's own, and their numbers are other ones there."""
        work = self.folder({1: impl_writes({"app.txt": "home page\n"}, ask="which colour of the home page?")})
        self.home.gh.create_issue("a thing of its own", "Acceptance: it is there.")
        there, before = self.raw()["github"], self.on_github()
        self.settings(lambda raw: raw.update(github={"kind": "local"}, decision_maker={"kind": "cli"}))
        self.onboard(str(work), "--check", CHECK)
        self.order("--project", "front")
        self.sia("approve", "1")
        self.sia("serve", "--until-idle", timeout=300, expect=3)  # it waits for the answer
        self.assertEqual([a["status"] for a in self.home.attempts()], ["waiting"])
        self.settings(lambda raw: raw.update(github=there))
        self.assertNotIn("home page", self.told_to_sias_own())
        k, (a,) = Kernel(self.home.path), self.home.attempts()
        self.assertRegex(workflow_host.triage_landscape(desks.of_run(k, a), a["id"])[0], 'on Order #1 "[^"]*home page')  # as what is said of it stays here too
        self.sia("answer", "1", "blue")
        self.sia("serve", "--until-idle", timeout=300)
        (a,) = self.home.attempts()
        self.assertEqual((a["status"], self.on_github()), ("succeeded", before), a["reason"])
        self.assertIn("blue", (self.home.kernel / "state/local-queue.json").read_text())
        for word in ("front", "home page", "app.txt", "blue"):
            self.assertNotIn(word, self.told_to_sias_own())

    def test_one_that_failed_before_that_is_not_offered_under_a_number_that_names_another_there(self):
        self.folder()
        self.home.gh.create_issue("a thing of its own", "Acceptance: it is there.")
        there = self.raw()["github"]
        self.settings(lambda raw: raw.update(github={"kind": "local"}))
        self.order()
        for title in ("make the home page", "a thing of its own"):
            self.sia("approve", "1")
            items = desks.sia(Kernel(self.home.path)).items
            items.begun(1, "a-0001")
            items.fail(1, "a-0001")
            self.assertRegex(self.sia("status"), f"sia approve 1 .*{title}")
            if title == "make the home page":
                self.settings(lambda raw: raw.update(github=there))
                self.assertNotIn("sia approve 1", self.sia("status"))
                front = desks.Desk(Kernel(self.home.path), name="front", repo="someone/front")
                self.assertEqual([*order_ops.without_yes(front, {1: items.get(1)}, None)], [(1, title, True)])
        (self.home.kernel / "state/local-queue.json").write_text("{")
        self.assertIn("sia approve 1", self.sia("status"))

    def test_a_line_that_names_a_project_by_either_name_is_not_told(self):
        self.folder()
        self.settings(lambda raw: raw.update(projects={"front": {"repo": "someone/store", "check": ["true"], "queue": "own"}}))
        lines = ["front#1 waits", "someone/store does not answer", "storefront is another word", "#7 waits"]
        self.assertEqual(keeper._without_projects(Kernel(self.home.path), "\n".join(lines)), "\n".join(lines[2:]))
        self.settings(lambda raw: raw["projects"].update(broken={"repo": "x"}))
        for kept in ("queue/someone/store", "local.git"):  # what SIA keeps of its Orders, and of a folder's commits
            (self.home.kernel / "state/projects/front" / kept).mkdir(parents=True)
            self.assertEqual(keeper._without_projects(Kernel(self.home.path), "\n".join(lines)), "\n".join(lines[1:]))
            shutil.rmtree(self.home.kernel / "state/projects/front")

    def test_its_orders_never_go_to_the_queue_on_github(self):
        work = self.folder()
        refused = "Its Orders are kept here too, and not in SIA's queue on GitHub"
        self.assertIn(refused[4:], self.onboard(str(work), "--check", CHECK, "--queue", "sia", expect=2))
        self.onboard(str(work), "--check", CHECK)
        self.assertNotIn("Order label", self.sia("project", "list"))
        before = self.snapshot()
        self.assertIn(refused[4:], self.sia("project", "queue", "front", "sia", expect=2))
        self.assertEqual(self.snapshot(), before)
        self.assertIn("on GitHub, or write an Order for front with `sia order add --project front --title", " ".join(self.sia("status").split()))
        self.assertEqual(self.raw()["projects"]["front"]["queue"], "own")  # an older SIA goes by this alone, for example after `sia switch-kernel --back`
        self.settings(lambda raw: raw["projects"]["front"].pop("queue"))  # as in a home that had no GitHub when it was connected
        before = self.on_github()
        self.assertIn("Opened: front#1.", self.order("--project", "front"))
        self.assertEqual(self.on_github(), before)

    def test_nobody_else_can_read_what_sia_writes_about_it(self):
        work = self.folder()
        self.assertIn("nobody else reads", self.onboard(str(work), "--check", CHECK, "--public", expect=2))
        self.onboard(str(work), "--check", CHECK)
        self.assertIn("nobody else reads", self.sia("project", "public", "front", "yes", expect=2))

    def test_an_issue_that_is_marked_as_the_folders_says_where_that_goes(self):
        work = self.folder()
        self.onboard(str(work), "--check", CHECK)
        n = self.home.gh.create_issue("make the home page", "Acceptance: there is app.txt.", labels=("project:front",))
        self.assertIn("Write one with `sia order add --project front`", self.sia("approve", str(n), expect=2))

    def test_orders_on_github_are_opened_there(self):
        work = self.folder()
        self.assertIn("read them there", self.sia("order", "list", expect=2))
        self.assertIn("Open an issue there", self.order(expect=2))
        self.onboard(str(work), "--check", CHECK)
        self.assertIn("Open an issue there", self.order(expect=2))
        self.settings(lambda raw: raw.setdefault("projects", {}).update(shop={"repo": "someone/shop", "branch": "main", "check": ["true"], "queue": "own"}))
        self.assertIn("the Orders of shop are on GitHub. Open an issue there", self.order("--project", "shop", expect=2))
        self.assertIn("write an Order for front with", " ".join(self.sia("status").split()))
        self.assertIn("No Orders yet", self.sia("order", "list"))

    def test_a_name_of_no_folder_is_no_project(self):
        self.folder()
        for args in (("project", "onboard", "local/front", "--check", CHECK), ("project", "add", "front", "local/front", "--check", CHECK)):
            self.sia(*args, expect=2)
        self.assertEqual(self.raw().get("projects", {}), {})

    def test_without_tests_sia_never_says_that_they_pass(self):
        work = self.folder({1: impl_writes({"app.txt": "home page\n"})})
        self.assertIn("while there are no tests yet, --check true", self.onboard(str(work), expect=2))
        said = self.onboard(str(work), "--check", "true")
        self.assertIn("takes each change that passes Review, as the project has no tests yet", said)
        self.assertNotIn("test command", said)
        self.assertNotIn("sia project try", said)
        self.assertIn("no tests yet", self.sia("project", "list"))
        self.assertIn("front has no tests yet", self.sia("project", "try", "front", expect=1))
        self.order("--project", "front")
        self.sia("approve", "front#1")
        self.sia("serve", "--until-idle", timeout=300)
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        (pr,) = json.loads((self.home.kernel / "state/projects/front/local-queue.json").read_text())["prs"].values()
        self.assertIn("front has no tests yet, so nothing tested this change", pr["body"])
        self.assertNotIn("sia project try", self.sia("status"))
        said = json.loads(self.sia("status", "--json"))
        self.assertEqual((said["tests_to_pass"], said["tests_passed"]), ([], []))
        self.assertFalse(json.loads(self.sia("project", "bring", "front", "--json"))["untested"])


if __name__ == "__main__":
    unittest.main()
