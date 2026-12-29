"""The packages of a project on Linux (ADR-0047): `sia project packages <name> yes` lets its tests, and the agents that work on it,
reach the hosts that the person named, and nothing else.

Fake agents and a fake GitHub in throwaway homes that take this machine for Linux (tests/linux_pretend.py). A proxy on this
machine stands in for the internet, and SIA resolves each name to a made-up address, so nothing leaves the machine. What the real
bubblewrap keeps closed is in tests/test_linux_isolation.py.
One command reruns it: python3 -m unittest tests.test_packages -v
"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import egress, launcher, projects, runs
from kernel.supervisor import Kernel
from tests.linux_pretend import pretend_linux
from tests.remote_pretend import Remote
from tests.test_egress import PUBLIC4, FakeProxy
from tests.test_parallel import impl_writes, reviewer_note
from tests.test_projects import Case as ProjectCase, git

OURS, OTHER, NEAR, GONE = "registry.example.com", "other.example.com", "near.example.com", "gone.example.com"
RESOLVES = f"""
import socket
from kernel import egress
real = egress.Relay.__init__
def resolve(host, *a, **k):
    if host == {GONE!r}:
        raise socket.gaierror(socket.EAI_NONAME, "not known")
    return [(2, 1, 6, "", ("192.168.1.7" if host == {NEAR!r} else {PUBLIC4!r}, 443))]
egress.Relay.__init__ = lambda relay, hosts, proxy: real(relay, hosts, proxy, resolve)
"""
# In the project: it asks for each host as an installer does, says what it was told, and fails when one is not open.
ASK = """import os, socket, sys
from urllib.parse import urlsplit
way_out, closed = urlsplit(os.environ.get("HTTPS_PROXY", "")), 0
for host in sys.argv[1:]:
    said = "no network"
    if way_out.port:
        with socket.create_connection((way_out.hostname, way_out.port)) as s:
            s.sendall(f"CONNECT {host if ':' in host else host + ':443'} HTTP/1.1\\r\\n\\r\\n".encode())
            said = s.recv(999).decode().partition("\\r\\n")[0]
    closed += " 200 " not in said
    print(host, said)
sys.exit(closed)
"""
ONE_ROUND = 5  # the calls of agents for an Order whose work is not handed back: three implement it, two review it
OPEN, REFUSED, NONE = "HTTP/1.1 200 Connection established", "HTTP/1.1 403 Forbidden", "no network"
OFFER, REASON = ("If the tests install packages, allow that with:\n    sia project packages front yes",
                 "If the tests install packages, allow that with: `sia project packages front yes`.")


class Case(ProjectCase):
    def setUp(self):
        with mock.patch.object(tempfile, "tempdir", "/tmp"):  # the way out is a socket in the home, and its path has a limit
            super().setUp()
        self.entry = pretend_linux(self, RESOLVES) / "entry.py"
        self.internet = FakeProxy()
        self.addCleanup(self.internet.close)

    def home_with(self, *asked: str, agent: dict | None = None, reviewer: dict | None = None) -> None:
        """A home with the project front, whose tests ask for these hosts, and what the agents of the first two Orders do."""
        self.home.setup({1: agent, 2: agent} if agent else {}, {1: reviewer} if reviewer else None, parallel=1)
        self.config(lambda raw: raw.update(network={"proxy": "http://127.0.0.1:%d" % self.internet.address[1]}))
        self.seed({"ask.py": ASK})
        self.register(check=" ".join(("python3 ask.py", *asked)))

    def config(self, change) -> None:
        file = self.home.kernel / "config.json"
        raw = json.loads(file.read_text())
        change(raw)
        file.write_text(json.dumps(raw))

    def named(self) -> list[str] | None:
        return json.loads((self.home.kernel / "config.json").read_text())["projects"]["front"].get("packages")

    def packages(self, *words: str, name: str = "front", expect: int = 0) -> str:
        r = self.home.sia("project", "packages", *([name] if name else []), *words)
        self.assertEqual((r.returncode, r.stderr), (expect, ""), r.stdout)
        return r.stdout

    def says(self, *command: str) -> str:
        r = self.home.sia(*command)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return " ".join(r.stdout.split())

    def run_of(self, *asked: str, word: tuple[str, ...] = (), agent: dict | None = None, reviewer: dict | None = None) -> dict:
        """One Order for front, whose tests ask for these hosts, done by an agent. The Run's record."""
        self.home_with(*asked, agent=agent or impl_writes({"app.txt": "home page\n"}), reviewer=reviewer)
        if word:
            self.packages(*word)
        self.file_for()
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        (a,) = self.home.attempts()
        return a


class TheWord(Case):
    def test_yes_says_what_is_open_and_for_whom_and_how_to_take_it_back(self):
        self.home_with()
        said = self.packages("yes")
        for host in ("registry.npmjs.org", "registry.yarnpkg.com", "pypi.org", "files.pythonhosted.org", "index.crates.io",
                     "static.crates.io", "proxy.golang.org", "sum.golang.org", "rubygems.org", "index.rubygems.org",
                     "repo.packagist.org"):
            self.assertIn(host, said)
            self.assertIn(host, self.named())
        for words in ("The tests of front, and the agents that work on it,", "Nothing else is open", "this computer", "its local network",
                      "To take that back: `sia project packages front no`", "`sia project try front`"):
            self.assertIn(words, said)
        self.assertIn("installs packages from registry.npmjs.org, ", self.says("project", "list"))
        for status in ("status", "status --all"):
            self.assertIn("front may install packages from the internet", self.says(*status.split()))
        self.assertIn("reach no host for packages from now on", self.packages("no"))
        self.assertIsNone(self.named())
        self.assertNotIn("packages from", self.says("project", "list"))
        for status in ("status", "status --all"):
            self.assertNotIn("install packages", self.says(*status.split()))
        self.assertEqual([(e["project"], bool(e["hosts"])) for e in self.home.events("project_packages_set")],
                         [("front", True), ("front", False)])

    def test_a_host_that_is_named_comes_beside_the_usual_ones_and_never_widens_a_list_made_by_hand(self):
        self.home_with()
        self.assertIn(OURS, self.packages("yes", OURS))
        self.assertEqual(set(self.named()), {*projects.USUAL_PACKAGES, OURS})
        self.config(lambda raw: raw["projects"]["front"].update(packages=[OURS]))
        self.assertNotIn("pypi.org", self.packages("yes", OTHER))
        self.assertEqual(self.named(), [OURS, OTHER])
        self.packages("yes")
        self.assertEqual(set(self.named()), {*projects.USUAL_PACKAGES, OURS, OTHER})

    def test_only_the_name_of_a_host_is_taken(self):
        self.home_with()
        self.packages("yes", OURS)
        before = self.named()
        for wrong in ("https://registry.example.com", "registry.example.com/npm", "registry.example.com:8443", "Registry.Example.com",
                      "*.example.com", "127.0.0.1", "169.254.169.254", "[::1]", "localhost", "registry.example.com."):
            with self.subTest(wrong):
                self.assertIn(f"Nothing changed: {wrong} is not the name of a host", self.packages("yes", OTHER, wrong, expect=2))
                self.assertEqual(self.named(), before)
                self.config(lambda raw: raw["projects"]["front"].update(packages=[OTHER, wrong]))
                self.assertIn("Project front's packages must be a list of host names", self.home.sia("project", "list").stdout)
                self.config(lambda raw: raw["projects"]["front"].update(packages=before))
        for wrong in (OURS, True, None, {OURS: True}, [7]):
            with self.subTest(wrong):
                self.config(lambda raw: raw["projects"]["front"].update(packages=wrong))
                self.assertIn("Project front's packages must be a list of host names", self.home.sia("project", "list").stdout)

    def test_what_is_typed_is_used_or_refused(self):
        self.home_with()
        self.packages("yes")
        before = self.named()
        for words, name in (((), "front"), (("maybe",), "front"), (("no", OURS), "front"), (("yes",), "nobody"), ((), "")):
            with self.subTest(words, name=name):
                self.assertRegex(self.packages(*words, name=name, expect=2), "^(Not|Nothing) changed: ")
                self.assertEqual(self.named(), before)
        self.assertIn("unrecognized arguments: more", self.home.sia("project", "public", "front", "yes", "more").stderr)

    def test_a_no_is_taken_whatever_else_is_wrong_in_the_settings(self):
        self.home_with()
        for change in (lambda entries: entries.update(other={"repo": "nonsense"}), lambda entries: entries["front"].update(packages=True)):
            self.packages("yes")
            self.config(lambda raw: change(raw["projects"]))
            self.assertIn("Nothing changed", self.packages("yes", expect=2))
            self.packages("no")
            self.assertIsNone(self.named())
            self.config(lambda raw: raw["projects"].pop("other", None))

    def test_an_entry_written_wrong_by_hand_comes_with_what_repairs_it(self):
        self.home_with()
        self.config(lambda raw: raw["projects"]["front"].update(packages="registry.example.com"))
        commands = re.findall("`sia project packages front (.+?)`", self.packages("yes", expect=2))
        self.assertEqual(commands, ["no", "yes"])
        for command in commands:
            self.packages(command)
        self.assertEqual(self.named(), [*projects.USUAL_PACKAGES])

    def test_it_stays_with_the_repository_it_was_said_of(self):
        self.home_with()
        self.packages("yes")
        self.register(check="true")
        self.assertTrue(self.named(), "the same repository with another test command")
        self.assertIn("Give it again then what else it had: a goal, a Line of its own, and on Linux its packages.",
                      self.says("project", "remove", "front"))
        self.register(check="true")
        self.assertIsNone(self.named())
        self.packages("yes")
        self.config(lambda raw: raw["projects"]["front"].update(branch=7))  # one that nobody can read is written anew
        self.assertEqual(self.home.sia("project", "add", "front", "someone/another", "--check", "true").returncode, 0)
        self.assertIsNone(self.named())

    def test_what_the_file_does_not_say_is_closed_from_the_next_start_on(self):
        self.home_with()
        self.packages("yes", OURS)
        file, k = self.home.kernel / "config.json", Kernel(self.home.path)
        k.config.keep_last_good(file.read_text())
        k.config.follow_last_good = True  # as the dispatcher and the processes it starts
        good = json.loads(file.read_text())
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            for what, front, hosts in (("the word", {}, (*projects.USUAL_PACKAGES, OURS)), ("one host is left", {"packages": [OURS]}, (OURS,)),
                                       ("one more is there, and nobody checked it yet", {"packages": [OURS, OTHER]}, (OURS,)),
                                       ("no word", {"packages": None}, ())):
                with self.subTest(what):
                    file.write_text(json.dumps({**good, "parallel_attempts": "3 at once",
                                                "projects": {"front": {**good["projects"]["front"], **front}}}))
                    self.assertEqual(projects.packages(k, "front"), hosts)
            file.write_text("{")
            self.assertEqual(projects.packages(k, "front"), (), "nobody can tell")
            self.assertEqual(projects.packages(k, "other"), ())

    def test_a_yes_that_no_run_goes_by_yet_says_so_and_what_to_put_right(self):
        """With another setting wrong, a running SIA goes by the config from before, and one that starts refuses."""
        self.home_with()
        self.config(lambda raw: raw.update(parallel_attempts="3 at once"))
        for words in ((), (OURS,)):
            said = self.packages("yes", *words)
            self.assertRegex(said, r"^Allowed, but no Run goes by this change yet: another setting in the Kernel config is wrong\. .+ parallel_attempts, "
                                   r".+ is '3 at once'\. It must be a whole number of 1 or more\.\nOnce that is right, the tests of front, and")
            self.assertIn("registry.npmjs.org", said)
        self.assertIn(OURS, self.named())
        k = Kernel(self.home.path)
        self.assertEqual(k.config.for_runs, k.config.real, "no SIA has worked here yet, so there is no config from before")
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            for before, may_install in ((lambda front: front.pop("packages"), False), (lambda front: None, True)):
                raw = {**json.loads((self.home.kernel / "config.json").read_text()), "parallel_attempts": 1}
                before(raw["projects"]["front"])
                k.config.keep_last_good(json.dumps(raw))
                self.assertEqual("front may install packages" in projects.packages_said(k), may_install)
        self.config(lambda raw: raw.update(parallel_attempts=1))
        self.assertTrue(self.packages("yes").startswith("The tests of front, and the agents that work on it, may install packages."))

    def test_what_is_said_after_tests_that_failed_goes_by_what_the_runs_reach(self):
        self.home_with()
        self.packages("yes")
        file, k = self.home.kernel / "config.json", Kernel(self.home.path)
        usual = json.loads(file.read_text())
        without = json.loads(json.dumps(usual))
        del without["projects"]["front"]["packages"]
        both = json.loads(json.dumps(usual))
        both["projects"]["front"]["packages"].append(OURS)
        why = (", but SIA does not go by that yet: another setting in the Kernel config is wrong, and until it is right SIA goes by the config "
               "from before. This names it:")
        offer = f"The tests asked for {OTHER}, which is closed for this project. Allow it with:"
        for before, now, missed, begins in ((without, usual, {}, f"You allowed packages for front{why}"),
                                            (usual, both, {OURS: egress.UNLISTED}, f"You allowed {OURS}{why}"),
                                            (usual, both, {OURS: egress.UNLISTED, OTHER: egress.UNLISTED}, offer),
                                            (usual, usual, {}, None), (both, both, {OURS: egress.UNLISTED}, None),
                                            (usual, usual, None, None), (without, None, {}, "The Kernel config cannot be read, so nobody can tell "
                                                                         "what you allowed for packages. This says what is wrong:")):
            k.config.keep_last_good(json.dumps(before))
            file.write_text(json.dumps({**now, "parallel_attempts": "3 at once"}) if now else "{")
            for k.config.follow_last_good in (True, False):  # a Run, and what a person types
                with self.subTest(begins, missed=missed, a_run=k.config.follow_last_good), mock.patch.object(launcher, "SYSTEM", "linux"):
                    self.assertEqual(k.config.file, k.config.last_good if k.config.follow_last_good else file)
                    said = projects.about_packages(k, "front", missed)
                    self.assertEqual(len(said), 1 if begins else 0, said)
                    for text, command in said:
                        self.assertEqual((text, command), (begins, ("project", "packages", "front", "yes", OTHER) if begins == offer else ("doctor",)))
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            self.assertEqual(projects.closed_hosts(k, "front", {OTHER: egress.OTHER_PORT}), [], "an agent can ask on 443")

    def test_on_a_mac_it_changes_nothing(self):
        self.home_with()
        k = Kernel(self.home.path)
        with mock.patch.object(launcher, "SYSTEM", "darwin"):
            for allow in (True, False):
                done, said = projects.set_packages(k, "front", allow)
                self.assertEqual(done, allow)
                self.assertRegex(said, "^Nothing changed.+ on macOS .+ reach the internet already")
            self.assertIsNone(self.named())
            self.config(lambda raw: raw["projects"]["front"].update(packages=[OURS]))
            self.assertEqual(projects.packages(k, "front"), (), "the sandbox of macOS has no such way out")
            self.assertNotIn("packages", projects.list_text(k))


class TheTests(Case):
    """`sia project try` and the check of a Run: the same way out, and the same words when it is missing."""

    def tried(self, passes: bool = False) -> str:
        """`sia project try front` as a program hears it. A person hears the same, with what to do at the end."""
        r = self.home.sia("project", "try", "front", "--json")
        said = json.loads(r.stdout)
        self.assertEqual((r.returncode, said["passed"]), (0, True) if passes else (1, False), said["says"])
        told = "\n".join((said["says"], *said["notes"]))
        self.assertEqual(told.count("sia project packages"), int("sia project packages" in told), "only once")
        return told

    def test_they_reach_what_the_person_named_and_nothing_else(self):
        self.home_with(OURS)
        self.assertIn(f"{OURS} {NONE}", self.tried())
        self.assertEqual(self.internet.asked, [])
        self.packages("yes", OURS)
        self.assertIn(f"{OURS} {OPEN}", self.tried(passes=True))
        self.assertEqual(self.internet.asked, [f"CONNECT {PUBLIC4}:443 HTTP/1.1"], "by the address that SIA looked at")
        self.packages("no")
        self.assertIn(f"{OURS} {NONE}", self.tried(), "at once")

    def test_no_model_is_open_to_them(self):
        """The address of a program's model is open to that program alone (supply.Program.egress)."""
        self.home_with("api.anthropic.com")
        self.packages("yes")
        self.assertIn(f"api.anthropic.com {REFUSED}", self.tried())

    def test_tests_that_fail_without_the_word_end_with_it(self):
        self.home_with(OURS)
        self.assertTrue(self.tried().endswith("\n" + OFFER))
        said = self.home.sia("project", "try", "front").stdout
        self.assertEqual((said.rstrip().endswith("\n" + OFFER), said.count(OFFER)), (True, 1), said)
        self.assertIn(", or give another command: ", said)
        self.assertEqual(self.notes(), [OFFER], "SIA's page shows it, also when it is loaded again")

    def notes(self) -> list[str]:
        """What SIA's page shows of the try that did not pass."""
        (seen,) = json.loads(self.home.sia("status", "--json").stdout)["tests_to_pass"]
        self.assertEqual(list(seen), ["name", "passed", "says", "notes", "at"])
        return seen["notes"]

    def test_what_is_said_of_an_earlier_try_goes_by_what_is_open_now(self):
        """The person acts on it, and it says what is left to do before the tests have run once more."""
        third = "third.example.com"
        self.home_with(OURS, OTHER, third)
        self.tried()
        self.assertEqual(self.notes(), [OFFER])
        self.packages("yes")
        self.assertEqual(self.notes(), [], "the word is given")
        self.packages("no")
        self.assertEqual(self.notes(), [OFFER], "and taken back")
        self.packages("yes")
        self.tried()
        all_three = [f"The tests asked for {OURS}, {OTHER} and {third}, which are closed for this project. Allow them with:\n"
                     f"    sia project packages front yes {OURS} {OTHER} {third}"]
        self.assertEqual(self.notes(), all_three)
        self.packages("yes", OTHER)
        self.assertEqual(self.notes(), [f"The tests asked for {OURS} and {third}, which are closed for this project. Allow them with:\n"
                                        f"    sia project packages front yes {OURS} {third}"])
        self.packages("yes", OURS, third)
        self.assertEqual(self.notes(), [])
        self.packages("no")
        self.assertEqual(self.notes(), all_three)
        self.packages("yes", OURS, OTHER, third)
        self.tried(passes=True)

    def test_what_they_asked_for_and_did_not_get_is_named_with_the_command_that_allows_it(self):
        self.home_with(OURS, "pypi.org", OTHER)
        self.packages("yes")
        *_, says, command = self.tried().splitlines()
        self.assertEqual((says, command), (f"The tests asked for {OURS} and {OTHER}, which are closed for this project. Allow them with:",
                                           f"    sia project packages front yes {OURS} {OTHER}"))
        self.packages(*command.split()[4:])
        self.tried(passes=True)
        self.register(check=f"python3 ask.py {OURS} registry.example.org")
        self.assertEqual(self.tried().splitlines()[-2:], [
            "The tests asked for registry.example.org, which is closed for this project. Allow it with:",
            "    sia project packages front yes registry.example.org"])

    def test_a_host_that_is_allowed_and_not_reached_comes_with_the_reason(self):
        self.home_with(NEAR, GONE, f"{OURS}:8443")
        self.packages("yes", NEAR, GONE, OURS)
        for reasons in ((f"{NEAR} has an address on this computer or in its local network, which stays closed.",
                         f"No address was found for {GONE}.",
                         f"The tests asked for {OURS} on another port than 443, and only port 443 is open."),
                        (f"The proxy of this computer did not connect to {OTHER}.",)):
            with self.subTest(reasons):
                self.assertEqual(json.loads(self.home.sia("project", "try", "front", "--json").stdout)["notes"], [*reasons])
                self.assertEqual(self.notes(), [*reasons])
                self.assertEqual(self.home.sia("project", "try", "front").stdout.splitlines()[-len(reasons):], [*reasons])
            self.packages("yes", OTHER)
            self.register(check=f"python3 ask.py {OTHER}")
            self.internet.answer = b"HTTP/1.1 403 Forbidden\r\n\r\n"

    def test_tests_that_fail_for_another_reason_say_nothing_of_packages(self):
        self.home_with()
        self.packages("yes")
        self.register(check="test -f app.txt")
        self.assertNotIn("sia project packages", self.tried())
        with mock.patch.object(launcher, "SYSTEM", "darwin"):
            self.assertEqual(projects.about_packages(Kernel(self.home.path), "front", {}), [], "on macOS nothing is closed to them")

    def test_the_check_of_a_run_reaches_them_too(self):
        a = self.run_of(OURS, word=("yes", OURS))
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertIn(f"CONNECT {PUBLIC4}:443 HTTP/1.1", self.internet.asked)
        self.assertNotIn(OURS, json.dumps({key: value for key, value in a.items() if key != "project"}),
                         "what is open is no part of a Run: it is read when a program starts")
        self.assertNotIn("packages", a["project"])

    def test_a_run_whose_check_fails_without_the_word_ends_with_it(self):
        a = self.run_of(OURS)
        self.assertEqual(a["status"], "failed")
        self.assertTrue(a["reason"].endswith(". " + REASON), a["reason"])
        self.assertEqual(a["reason"].count("sia project packages"), 1)
        self.assertNotIn("sia project packages", a["merge_note"], "the agent cannot allow it")
        self.assertIn("sent back to Implement 2 times", a["reason"], "it asked for no host, so the agent may repair it")

    def test_a_run_that_goes_by_the_config_from_before_the_word_says_that(self):
        self.home_with(OURS, agent=impl_writes({"app.txt": "home page\n"}))
        serve = self.home.background("serve")
        self.addCleanup(serve.communicate)
        self.addCleanup(self.home.sia, "stop")
        self.home.wait_for((self.home.kernel / "state/config-in-use.json").is_file)
        self.config(lambda raw: raw.update(parallel_attempts="3 at once"))
        self.packages("yes", OURS)
        self.assertNotIn("front may install packages", self.says("status"))
        self.file_for()
        self.home.wait_for(lambda: self.home.attempts() and self.home.attempts()[0]["status"] == "failed")
        reason = self.home.attempts()[0]["reason"]
        self.assertTrue(reason.endswith("You allowed packages for front, but SIA does not go by that yet: another setting in the Kernel config is wrong, "
                                        "and until it is right SIA goes by the config from before. This names it: `sia doctor`."), reason)
        self.assertNotIn("3 at once", reason, "it can stand where everyone reads it")
        self.assertNotIn("sia project packages", reason, "it is given already")

    def test_a_run_whose_check_asked_for_another_host_names_it(self):
        a = self.run_of(OURS, word=("yes",))
        self.assertEqual(a["status"], "failed")
        self.assertTrue(a["reason"].endswith(f". The tests asked for {OURS}, which is closed for this project. Allow it with: "
                                             f"`sia project packages front yes {OURS}`."), a["reason"])
        self.assertEqual(len(self.home.calls()), ONE_ROUND, "no agent can open it, so none is asked to")
        self.assertNotIn("sent back", a["reason"])

    def test_a_closed_host_that_the_tests_passed_without_is_not_why_they_fail(self):
        """Such as that of a tool which reports its use: an agent may repair what does fail."""
        self.home_with(agent=impl_writes({"app.txt": "home page\n"}))
        self.packages("yes")
        self.register(check=f"sh -c 'python3 ask.py {OURS}; test ! -f app.txt'")
        self.tried(passes=True)
        self.file_for()
        self.serve()
        a, _ = self.home.attempts()  # so SIA tries it once more by itself, too
        self.assertIn("sent back to Implement 2 times", a["reason"])
        self.assertIn(f"The tests asked for {OURS}, which is closed for this project", a["reason"], "what is so is said all the same")

    def test_sia_tries_an_order_once_more_but_for_a_host_that_only_the_person_can_open(self):
        self.home_with(agent=impl_writes({"app.txt": "home page\n"}))
        self.register(check=f"sh -c 'test ! -f app.txt || python3 ask.py {OURS}'")
        self.tried(passes=True)
        self.file_for()
        self.serve()
        self.assertEqual([a["reason"].endswith(REASON) for a in self.home.attempts()], [True, True], "that they lack packages is a guess")
        self.packages("yes")
        self.file_for()
        self.serve()
        *_, a = self.home.attempts()
        self.assertEqual((a["number"], a["project"]["closed_hosts"]), (3, [OURS]))

    def test_a_remote_check_that_fails_is_handed_back_whatever_the_tests_asked_for(self):
        self.home_with(agent=impl_writes({"app.txt": "home page\n"}))
        self.packages("yes")
        self.register(check=f"sh -c 'python3 ask.py {OURS}; true'")
        far = Remote(self)
        far.patch(self.entry)
        self.config(lambda raw: raw.update(remote_checks={"far": far.config(["false"], required_for=["front"])}))
        self.file_for()
        self.serve()
        (a,) = self.home.attempts()
        self.assertRegex(a["reason"], r"^Remote check far failed: .+\(sent back to Implement 2 times, and not sent back again\)")
        self.assertNotIn("sia project packages", a["reason"])

    def test_a_run_whose_check_asked_for_a_host_in_the_local_network_ends_with_that(self):
        a = self.run_of(NEAR, word=("yes", NEAR))
        self.assertTrue(a["reason"].endswith(f"{NEAR} has an address on this computer or in its local network, which stays closed."), a["reason"])
        self.assertEqual(len(self.home.calls()), ONE_ROUND)

    def test_a_check_that_failed_after_a_merge_is_not_handed_back_for_a_closed_host_either(self):
        self.home_with(OURS, agent=impl_writes({"app.txt": "home page\n"}, sleep=4))
        self.packages("yes")
        self.file_for()
        serve = self.home.background("serve", "--until-idle")
        self.addCleanup(serve.communicate)
        self.home.wait_for(lambda: self.home.attempts() and self.home.attempts()[0]["project"].get("base_commit"))
        self.seed_more("other.txt")
        self.home.wait_for(lambda: not runs.unfinished(self.home.attempts()[0]))
        (a,) = self.home.attempts()
        self.assertEqual((a["status"], len(self.home.calls())), ("failed", ONE_ROUND), a["reason"])
        self.assertIn(f"`sia project packages front yes {OURS}`", a["reason"])

    def seed_more(self, name: str) -> None:
        """Meanwhile somebody else commits this file to the branch that SIA delivers to."""
        with tempfile.TemporaryDirectory() as d:
            git(Path(d), "clone", "-q", "-b", "main", str(self.remote()), "work")
            (Path(d) / "work" / name).write_text("theirs\n")
            git(Path(d) / "work", "add", "-A")
            git(Path(d) / "work", "commit", "-q", "-m", "meanwhile")
            git(Path(d) / "work", "push", "-q", "origin", "HEAD:main")

    def test_tests_that_have_no_end_say_it_too(self):
        """An installer that waits for a network it does not have can outlast them."""
        self.home_with(agent=impl_writes({"app.txt": "home page\n"}))
        self.register(check="sleep 77")
        self.config(lambda raw: raw.update(checks_timeout_seconds=1))
        said = json.loads(self.home.sia("project", "try", "front", "--json").stdout)
        self.assertEqual((said["passed"], said["notes"]), (None, [OFFER]))
        self.file_for()
        self.serve()
        (a,) = self.home.attempts()
        self.assertRegex(a["reason"], r"^The project's check \(`sleep 77`\) ran 1 seconds and had not finished.+ " + re.escape(REASON) + "$")


class TheAgents(Case):
    def hosts_of_agents(self) -> dict[str, set[str]]:
        """What the agents were told when they asked, by role."""
        said: dict[str, set[str]] = {}
        for call in self.home.calls():
            said.setdefault(call["role"], set()).update(line for ran in call.get("ran", []) for line in ran["tail"].splitlines())
        return said

    def test_the_agents_that_work_on_it_reach_them_too(self):
        """An agent runs the tests itself before it hands its work over, and Review reads and runs what it made."""
        asks = {"run": [["python3", "-c", ASK, OURS, OTHER]]}
        for word, told in ((("yes", OURS), {f"{OURS} {OPEN}", f"{OTHER} {REFUSED}"}), ((), {f"{OURS} {NONE}", f"{OTHER} {NONE}"})):
            with self.subTest(word):
                self.setUp()
                a = self.run_of(word=word, agent={**impl_writes({"app.txt": "home page\n"}), **asks}, reviewer={**reviewer_note(1), **asks})
                self.assertEqual(a["status"], "succeeded", a["reason"])
                self.assertEqual(self.hosts_of_agents(), {"implementer": told, "reviewer": told})

    def test_sias_own_work_gets_no_way_out(self):
        """The word is for one project. A Run of SIA's own part has none, and nothing it checks reaches the internet."""
        ask = {"run": [["python3", "-c", ASK, OURS]]}
        self.home_with(agent={**impl_writes({"sia/x.py": "X = 1\n"}), **ask})
        self.packages("yes", OURS)
        self.approve(1)
        self.serve()
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(self.hosts_of_agents()["implementer"], {f"{OURS} {NONE}"})
        self.assertEqual(self.internet.asked, [])


if __name__ == "__main__":
    unittest.main()
