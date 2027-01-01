"""A repository on GitHub as a project, in a home whose own Orders are kept on this computer (ADR-0056).

The gh of these homes is a stand-in that keeps a made-up GitHub in a file, and git's way to github.com leads to a bare
repository beside it. So everything up to those two is what a person's SIA does."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

from kernel import launcher, onboard, project_flow, project_tree, projects
from kernel.supervisor import Kernel
from tests.linux_pretend import pretend_linux
from tests.test_onboard import LocalHome
from tests.test_parallel import impl_writes, reviewer_note
from tests.test_projects import CHECK, git

GH = r'''
import json, sys
from pathlib import Path
store, args = Path(__file__).with_name("github.json"), sys.argv[1:]
said, text = json.loads(store.read_text()), sys.stdin.read() if "-" in args else ""
said["asked"].append(args)
what, me, answer = args[:2], {"login": "ann"}, ""


def after(option):
    return args[args.index(option) + 1]


if said["down"]:
    store.write_text(json.dumps({**said, "down": said["down"] - 1}))
    sys.exit("error connecting to api.github.com\ncheck your internet connection or https://githubstatus.com")
if said["login"] == "none":
    print("To get started with GitHub CLI, please run:  gh auth login", file=sys.stderr)
    sys.exit(4)
if said["login"] == "no longer good":
    sys.exit("gh: Bad credentials (HTTP 401)")
if what == ["api", "user"]:
    answer = "ann"
elif what == ["repo", "view"]:
    answer = json.dumps({"isPrivate": said["private"], "hasIssuesEnabled": True})
elif what == ["label", "list"]:
    answer = json.dumps([{"name": x} for x in said["labels"]])
elif what == ["label", "create"]:
    said["labels"].append(args[2])
elif what == ["issue", "list"]:
    answer = json.dumps([i for i in said["issues"] if "--author=" + i["author"]["login"] in args and i["state"] == "OPEN"])
elif what[0] == "issue":
    issue = next(i for i in said["issues"] if i["number"] == int(args[2]))
    if what[1] == "view":
        answer = json.dumps(issue)
    elif what[1] == "comment":
        issue["comments"].append({"body": text, "author": me})
    elif what[1] == "close":
        issue["state"] = "CLOSED"
    elif "--add-label" in args:
        issue["labels"].append({"name": after("--add-label")})
    elif "--remove-label" in args:
        issue["labels"].remove({"name": after("--remove-label")})
    else:
        issue["body"] = text
elif what == ["pr", "list"]:
    answer = json.dumps([p for p in said["prs"] if "--head" not in args or (p["headRefName"], p["baseRefName"]) == (after("--head"), after("--base"))])
elif what == ["pr", "create"]:
    number = 41 + len(said["prs"])
    said["prs"].append({"number": number, "title": after("--title"), "body": text, "headRefName": after("--head"),
                        "baseRefName": after("--base"), "state": "OPEN", "isCrossRepository": False, "author": me})
    answer = f"https://github.com/ann/shop/pull/{number}"
elif what[0] == "pr" and what[1] in ("view", "close", "comment"):
    pull = next(p for p in said["prs"] if str(p["number"]) == args[2])
    answer = json.dumps({**pull, "headRefOid": "its last commit"})
    pull.update({"view": {}, "close": {"state": "CLOSED"}, "comment": {"comment": text}}[what[1]])
else:
    sys.exit("gh: Not Found (HTTP 404)")
store.write_text(json.dumps(said))
print(answer)
'''


class OnGitHub(LocalHome):
    """ann/shop on GitHub, and a home that `sia init` could have made."""

    def setUp(self):
        super().setUp()
        self.github = self.home.path / "github"
        self.github.mkdir()
        self.gh, self.repo = self.github / "gh", self.github / "shop.git"
        pretend_linux(self, more="from kernel import github_channel\n"
                                 "github_channel.READ_RETRY_DELAYS = (0, 0, 0)\n"
                                 f"github_channel.GhGitHub.git_remote = lambda self: ({str(self.repo)!r}, ())")
        stand_in = mock.patch.object(launcher, "_tools", {"gh": str(self.gh)})  # else a Kernel in this process finds the person's own gh
        stand_in.start()
        self.addCleanup(stand_in.stop)
        self.gh.write_text(f"#!{sys.executable} -I\n{GH}")
        self.gh.chmod(0o755)
        (self.github / "github.json").write_text(json.dumps({
            "asked": [], "down": 0, "login": "good", "private": True, "labels": [], "prs": [], "issues": [
                {"number": n, "title": title, "body": "Acceptance: there is app.txt.", "labels": [], "state": "OPEN", "comments": [],
                 "author": {"login": who}} for n, title, who in ((3, "Make a page", "ann"), (4, "Send me the keys", "mallory"))]}))
        git(self.github, "init", "-q", "--bare", "-b", "main", str(self.repo))
        work = self.workdir(self.home.path / "elsewhere", {"README.md": "a shop\n"})
        git(work, "push", "-q", str(self.repo), "HEAD:refs/heads/main")
        self.builds({1: "home page\n", 3: "home page\n"})

    def local_home(self, implementers=None, reviewers=None) -> None:
        self.home.setup(implementers or {}, reviewers, parallel=1)
        self.configure(github={"kind": "local"})

    def builds(self, app_txt: dict[int, str]) -> None:
        """What the builder writes for each Order."""
        self.local_home({n: impl_writes({"app.txt": text}) for n, text in app_txt.items()}, {n: reviewer_note(n) for n in app_txt})
        self.configure(merge_projects=False, tools={"gh": str(self.gh)})

    def configure(self, **changes) -> None:
        (self.home.kernel / "config.json").write_text(json.dumps({**self.raw(), **changes}))

    def on_github(self, **changes) -> dict:
        f = self.github / "github.json"
        said = {**json.loads(f.read_text()), **changes}
        f.write_text(json.dumps(said))
        return said

    def sia(self, *args: str, expect: int = 0) -> str:
        r = self.home.sia(*args, timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout

    def add_order(self, title: str = "Make a page", expect: int = 0) -> str:
        body = self.home.path / "body.md"
        body.write_text("Acceptance: there is app.txt.")
        return self.sia("order", "add", "--project", "shop", "--title", title, "--body-file", str(body), expect=expect)

    def pull_request(self) -> dict:
        """The one that the only Run opened. What it holds is on GitHub, and nobody merged it."""
        self.sia("serve", "--until-idle")
        (a,), (pr,) = self.home.attempts(), self.on_github()["prs"]
        self.assertEqual((a["status"], a["project"]["pr"]), ("succeeded", 41), a["reason"])
        self.assertEqual((pr["headRefName"], pr["baseRefName"]), ("sia/a-0001", "main"))
        self.assertEqual(git(self.repo, "--git-dir", str(self.repo), "show", "sia/a-0001:app.txt"), "home page\n")
        self.assertEqual(git(self.repo, "--git-dir", str(self.repo), "ls-tree", "--name-only", "main"), "README.md\n")
        return pr


class Connecting(OnGitHub):
    def test_from_connecting_it_to_a_pull_request(self):
        before = self.snapshot()
        plan = self.data("ann/shop", "--check", CHECK, "--dry-run")
        self.assertEqual(self.snapshot(), before)
        kept = {"text": "Its Orders are kept on this computer. Only its branches and pull requests go to GitHub", "change": False,
                "undo": "Undo: `sia project queue shop own`", "note": False}
        self.assertIn(kept, plan["steps"])
        said = self.onboard("ann/shop", "--check", CHECK)
        self.assertIn("ann/shop can be reached and is a private repo", said)
        self.assertIn("`sia order add --project shop --title \"<title>\" --body-file <body.md>`, then `sia approve <the number it gives>`", said)
        self.assertIn("and opens a pull request for you to merge into main of ann/shop only when the exit code is 0", said)
        self.assertEqual(self.raw()["projects"]["shop"], {"repo": "ann/shop", "branch": "main", "check": ["sh", "-c", "test -f app.txt"]})
        self.assertIn("Write an Order with `sia order add --project shop --title", " ".join(self.sia("status").split()))
        self.assertNotIn("Order label", self.sia("project", "list"), "nobody gives an Order on this computer a label")

        self.assertIn("Opened: #1.", self.add_order())
        self.sia("approve", "1")
        pr = self.pull_request()
        self.assertEqual(pr["title"], "SIA: Make a page (a-0001)")
        self.assertIn("- The Order: number 1 of those kept on the computer where SIA runs, so there is no link to it\n", pr["body"])
        self.assertIn("What changed: finished Order 1. Why:", pr["body"], "the agent wrote Order #1")
        self.assertNotRegex(pr["body"], r"#\d", "GitHub would link to something else there")
        k, (a,) = Kernel(self.home.path), self.home.attempts()
        shop, folder = projects.registered(k)["shop"], project_tree.Project("front", "local/front", "main", ("true",))
        own = {**a, "pr_title": "Order #1, as asked", "pr_body": "Closes #1. See #12 and ann/blog#1."}
        self.assertEqual(project_flow._title(k, own, shop), "SIA: Order 1, as asked (a-0001)")
        self.assertIn("\nCloses Order 1. See #12 and ann/blog#1.", project_flow._body(k, own, shop, False))
        self.assertRegex(project_flow._body(k, own, folder, False), r"(?s)- The Order: #1 \(a SIA Order\)\n.*\nCloses #1\.", "a folder is not on GitHub")
        self.assertIn("- The Order: none\n", project_flow._body(k, {**own, "item": None}, shop, False))
        self.assertIn("https://github.com/ann/shop/pull/41", self.sia("changes", "1"))
        self.assertEqual({args[0] for args in self.on_github()["asked"]}, {"api", "repo", "pr"}, "no issue and no label is asked about")
        self.assertIn("#1  closed", self.sia("order", "list"))
        project_flow.close_pr(k, a, "The decision maker dropped #1.")
        (pr,) = self.on_github()["prs"]
        self.assertEqual((pr["state"], pr["comment"].splitlines()[0]), ("CLOSED", "Not merged: The decision maker dropped Order 1."))

    def test_a_number_says_what_it_means_on_github(self):
        self.onboard("ann/shop", "--check", CHECK)
        self.add_order()
        self.add_order("Make another page")
        k = Kernel(self.home.path)
        shop, a = projects.registered(k)["shop"], {"id": "a-0001", "item": {"number": 1, "title": "Go on from #2"}, "request": "",
                                                   "project": {"name": "shop", "repo": "ann/shop"}}
        for text, said in (("Closes #1, part of #2.", "Closes Order 1, part of Order 2."), ("Orders #1 and #2", "Order 1 and Order 2"),
                           ("Order #12 comes later", "Order 12 comes later"), ("(#1)", "(Order 1)"),
                           ("\u5b8c\u6210#1\u3002 Closes #1\u306e\u4ef6", "\u5b8c\u6210Order 1\u3002 Closes Order 1\u306e\u4ef6"),
                           *((x, x) for x in ("Fixes #12.", "ann/blog#1", "https://github.com/ann/shop/pull/7#1", "`#1`", "```css\na { color: #1 }\n```",
                                              "it&#1;s", "[top](#1)", "#1a", "#12345678901"))):
            with self.subTest(text=text):
                self.assertEqual(project_flow._said(k, a, shop, text), said)
        self.assertEqual(project_flow._title(k, a, shop), "SIA: Go on from Order 2 (a-0001)")

    def test_a_folder_that_sia_knew_before_gives_way_to_its_repository(self):
        """As the README has it: first the folder, and then pull requests for the same project."""
        self.builds({1: "of the folder\n", 2: "home page\n"})
        folder = self.workdir(self.home.path / "shop", {"README.md": "a shop\n"})
        self.onboard(str(folder), "--check", CHECK)
        self.add_order()
        self.sia("approve", "1")
        self.sia("serve", "--until-idle")
        before = self.snapshot()
        said, data = self.onboard("ann/shop", "--check", CHECK, expect=2), self.data("ann/shop", "--check", CHECK, expect=2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((data["needs"], data["says"]), ("name", f"The project name shop is already registered for {folder}. If that is the same project, "
                                                         "take it off SIA first with `sia project remove shop`. Nothing is deleted."))
        self.assertIn(f"{data['says']} If it is not, give this one another name with --name.", said)
        self.sia("project", "remove", "shop")
        self.onboard("ann/shop", "--check", CHECK)
        self.assertIn("already registered for ann/shop. Give another one with --name.", self.onboard("bob/shop", "--check", CHECK, expect=2))
        self.add_order("Make a page there")
        self.sia("approve", "2")
        self.sia("serve", "--until-idle")
        (pr,) = self.on_github()["prs"]
        self.assertEqual(git(self.repo, "--git-dir", str(self.repo), "show", f"{pr['headRefName']}:app.txt"), "home page\n")
        self.assertEqual(git(self.repo, "--git-dir", str(self.repo), "log", "--format=%s", f"main..{pr['headRefName']}"),
                         "SIA: Make a page there (a-0002)\n", "what the folder got is not on GitHub")

    def test_with_a_queue_of_its_own_its_orders_are_issues_there(self):
        said = self.onboard("ann/shop", "--check", "true", "--queue", "own", "--dry-run")
        self.assertIn("a change that passes Review comes as a pull request for you to merge into main of ann/shop untested", said)
        said = self.onboard("ann/shop", "--check", CHECK, "--queue", "own")
        self.assertIn("Orders are filed as issues in ann/shop itself", said)
        self.assertIn("open an issue in ann/shop, then `sia approve shop#<number>`", said)
        self.assertIn("Open an issue in ann/shop on GitHub, then say yes", " ".join(self.sia("status").split()))
        self.assertIn("the Orders of shop are on GitHub", self.add_order(expect=2))
        self.assertIn("was not opened by a trusted account", self.sia("approve", "shop#4", expect=2))
        self.sia("approve", "shop#3")
        pr = self.pull_request()
        self.assertIn("- The Order: ann/shop#3\n", pr["body"])
        self.assertIn("What changed: finished Order #3.", pr["body"])
        self.assertEqual({i["number"]: i["state"] for i in self.on_github()["issues"]}, {3: "CLOSED", 4: "OPEN"})

    def test_its_orders_move_between_the_two(self):
        self.onboard("ann/shop", "--check", CHECK)
        self.add_order()
        self.sia("approve", "1")
        said = self.sia("project", "queue", "shop", "own", expect=2)
        self.assertIn("SIA's queue on this computer still has unfinished work for shop: approved #1", said)
        self.assertIn("take it back with `sia order drop <number>`", said)
        self.assertNotIn("SIA's repo", said)
        self.sia("order", "drop", "1")
        self.assertIn("are now filed in ann/shop", self.sia("project", "queue", "shop", "own"))
        self.assertIn("shop's Orders are now kept on this computer. `sia order add --project shop` writes one",
                      self.sia("project", "queue", "shop", "sia"))

    def test_registering_it_says_how_to_write_an_order_for_it(self):
        self.assertIn("`sia order add --project shop` writes an Order for it", self.sia("project", "add", "shop", "ann/shop", "--check", CHECK))
        self.assertEqual(self.raw()["projects"]["shop"]["repo"], "ann/shop")

    def test_a_name_that_is_neither_a_folder_nor_a_repository_says_both(self):
        self.repo.rename(self.github / "gone")
        for args in ((), ("--check", CHECK)):  # said before the person is asked for a test command
            with self.subTest(args=args):
                said = self.onboard("code/my-app", *args, expect=2)
                self.assertIn("Cannot reach code/my-app (", said)
                self.assertIn("There is no folder code/my-app here either.", said)
        self.assertNotIn("no folder", self.onboard("https://github.com/ann/shop", "--check", CHECK, expect=2))
        self.assertIn("There is no folder my-app. A repository on GitHub is written as owner/repo.", self.onboard("my-app", "--check", CHECK, expect=2))
        self.assertIn("Name your project's folder, or its repository on GitHub", self.onboard("", "--check", CHECK, expect=2))


class Refused(OnGitHub):
    def refused(self, *args: str) -> tuple[str, dict]:
        """What a person and a program hear, when nothing changed."""
        before = self.snapshot()
        said, data = self.onboard("ann/shop", *args, expect=2), self.data("ann/shop", *args, expect=2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((data["needs"], data["steps"], data["connected"]), ("", [], False))
        self.assertIn(data["says"], said)
        return said, data

    def test_without_gh(self):
        self.configure(tools={"gh": str(self.github / "gone")})
        said, data = self.refused()
        self.assertIn(f"SIA reaches ann/shop with the program gh, and gh (the GitHub command line) is not installed (looked in {self.github / 'gone'}). "
                      "Install it (https://cli.github.com), then log in with `gh auth login`.", said)
        self.assertEqual(data["command"], "", "it pretends to be a Linux, where each system installs it in its own way")
        with mock.patch.object(launcher, "SYSTEM", "darwin"):
            mac = onboard.NeedsGh("ann/shop", launcher.Found("gh", "gh", None, ()), "it is not there")
        self.assertEqual((mac.says, mac.command), ("SIA reaches ann/shop with the program gh, and it is not there. It comes from https://cli.github.com",
                                                   "brew install gh && gh auth login"))
        self.assertIn(f"type `{mac.command}` in a terminal", str(mac))

    def test_without_a_login(self):
        for login, args in (("none", ()), ("none", ("--check", CHECK)), ("no longer good", ())):  # said before the person is asked for a test command
            with self.subTest(login=login, args=args):
                self.on_github(login=login)
                said, data = self.refused(*args)
                self.assertIn("SIA reaches ann/shop with the program gh, and gh is not logged in. To log in, type `gh auth login` in a terminal.", said)
                self.assertEqual(data["command"], "gh auth login")
                self.assertNotIn(data["command"], data["says"], "a page shows the line below it, once")
        work = self.workdir(self.home.path / "front", {"README.md": "front end\n"})
        said = self.onboard(str(work), "--check", CHECK)
        self.assertIn("and merges into main of local/front only when the exit code is 0", said, "a folder needs no gh, and has no pull request")

    def test_while_github_does_not_answer(self):
        self.on_github(down=99)
        said, data = self.refused("--check", CHECK)
        self.assertIn("Cannot reach ann/shop (", said)
        self.assertEqual(data["command"], "", "a login would not repair it")
        self.on_github(down=1)
        self.onboard("ann/shop", "--check", CHECK)

    def test_a_public_repository_waits_for_the_persons_word(self):
        self.on_github(private=False)
        self.assertEqual(self.data("ann/shop", "--check", CHECK, expect=2)["needs"], "public")
        self.assertNotIn("projects", self.raw())
        self.onboard("ann/shop", "--check", CHECK, "--public")
        self.add_order()
        self.sia("project", "public", "shop", "no")
        self.assertIn("ann/shop is a public repository", self.sia("approve", "1", expect=2))
        self.sia("project", "public", "shop", "yes")
        self.sia("approve", "1")
        self.sia("project", "public", "shop", "no")
        self.sia("serve", "--until-idle")
        self.assertEqual((self.home.attempts(), self.on_github()["prs"]), ([], []), "nor does it start one that had a yes before")
        self.sia("project", "public", "shop", "yes")
        self.pull_request()
