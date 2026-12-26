"""The packages of a project on Linux (ADR-0047): `sia project packages <name> yes` lets its tests, and the agents that work on it,
reach the hosts that the person named, and nothing else.

Fake agents and a fake GitHub in throwaway homes that take this machine for Linux (tests/linux_pretend.py). A proxy on this
machine stands in for the internet, and every name resolves to one made-up address, so nothing leaves the machine. What the real
bubblewrap keeps closed is in tests/test_linux_isolation.py.
One command reruns it: python3 -m unittest tests.test_packages -v
"""

from __future__ import annotations

import json
import unittest
from unittest import mock

from kernel import launcher, projects
from kernel.supervisor import Kernel
from tests.linux_pretend import pretend_linux
from tests.test_egress import PUBLIC4, FakeProxy
from tests.test_parallel import impl_writes, reviewer_note
from tests.test_projects import Case as ProjectCase

OURS, OTHER = "registry.example.com", "other.example.com"
RESOLVES = f"""
from kernel import egress
real = egress.Relay.__init__
egress.Relay.__init__ = lambda relay, hosts, proxy: real(relay, hosts, proxy, lambda *a, **k: [(2, 1, 6, "", ({PUBLIC4!r}, 443))])
"""
# In the project: it asks for each host as an installer does, says what it was told, and fails when one is not open.
ASK = """import os, socket, sys
from urllib.parse import urlsplit
way_out, closed = urlsplit(os.environ.get("HTTPS_PROXY", "")), 0
for host in sys.argv[1:]:
    said = "no network"
    if way_out.port:
        with socket.create_connection((way_out.hostname, way_out.port)) as s:
            s.sendall(f"CONNECT {host}:443 HTTP/1.1\\r\\n\\r\\n".encode())
            said = s.recv(999).decode().partition("\\r\\n")[0]
    closed += " 200 " not in said
    print(host, said)
sys.exit(closed)
"""
OPEN, REFUSED, NONE = "HTTP/1.1 200 Connection established", "HTTP/1.1 403 Forbidden", "no network"
OFFER = "If they install packages, let them: `sia project packages front yes`."


class Case(ProjectCase):
    def setUp(self):
        super().setUp()
        pretend_linux(self, RESOLVES)
        self.internet = FakeProxy()
        self.addCleanup(self.internet.close)

    def home_with(self, *asked: str, implementers: dict | None = None) -> None:
        """A home with the project front, whose tests ask for these hosts."""
        self.home.setup(implementers or {}, parallel=1)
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

    def test_it_stays_with_the_repository_it_was_said_of(self):
        self.home_with()
        self.packages("yes")
        self.register(check="true")
        self.assertTrue(self.named(), "the same repository with another test command")
        self.home.sia("project", "remove", "front")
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


if __name__ == "__main__":
    unittest.main()
