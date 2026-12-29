"""A folder that SIA has not seen before (kernel/new_folder.py): what its first commit would hold, `sia project first-commit`, which makes
it, and the command that SIA finds for its tests.

Real git in throwaway folders, a fake GitHub, no agent. One command reruns it: python3 -m unittest tests.test_new_folder -v
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from kernel import launcher, new_folder, projects, runs, sandbox_run
from kernel.supervisor import Kernel
from tests import test_start
from tests.test_onboard import LocalHome
from tests.test_projects import git


class Case(LocalHome):
    def setUp(self) -> None:
        super().setUp()
        self.local_home()
        self.k = Kernel(self.home.path)
        self.shop = self.home.path / "shop"
        self.shop.mkdir()

    def write(self, *names: str, folder: Path | None = None) -> None:
        """These files in the person's folder, each with its name in it."""
        for name in names:
            file = (folder or self.shop) / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(f"{name}\n")

    def out(self) -> dict[str, str]:
        """What stays out of the first commit, and why."""
        return dict(new_folder.look(self.shop).out)

    def asked(self, target: object = None, **how) -> dict:
        """What the page hears before a project is connected."""
        return json.loads(self.k.onboard(str(target or self.shop), dry_run=True, as_json=True, **how)[1])

    def first_commit(self, *args: str, folder: Path | None = None, expect: int = 0) -> str:
        r = self.home.sia("project", "first-commit", *([str(folder or self.shop)]), *args)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout.rstrip("\n")

    def committed(self, what: str = "HEAD") -> list[str]:
        return git(self.shop, "ls-tree", "-r", "-z", "--name-only", what).split("\0")[:-1]

    def assert_clean(self) -> None:
        self.assertEqual(git(self.shop, "status", "--porcelain"), "")


class WhatItHolds(Case):
    def test_what_can_hold_a_secret_stays_out(self):
        secret = [".env", ".env.local", "api/.env", "server.pem", "server.key", "a.p12", "a.pfx", "a.jks", "a.keystore", "a.kdbx", "id_rsa", "id_dsa.old",
                  "id_ecdsa", "keys/id_ed25519.pub", "credentials.json", "credentials-shop.json", "service-account-1.json", ".netrc", ".npmrc", ".pypirc",
                  "prod.env", ".envrc", "putty.ppk", "serviceAccountKey.json", "client_secret_1.json", "secrets.json", "secrets.yml", "infra/terraform.tfstate",
                  "terraform.tfstate.backup", ".git-credentials"]
        self.write(*secret, ".ssh/known_hosts", ".aws/config", "old/.gnupg/ring", ".env.example", ".env.sample", ".env.template", "env.js", "example.env")
        self.assertEqual(self.out(), {x: "secret" for x in (*secret, ".ssh/", ".aws/", "old/.gnupg/")})
        self.assertEqual(new_folder.look(self.shop).paths, (".gitignore", ".env.example", ".env.sample", ".env.template", "env.js", "example.env"))

    def test_what_a_tool_makes_stays_out_whatever_its_folder_is_called(self):
        self.write("node_modules/a/i.js", "web/node_modules/b.js", "__pycache__/a.pyc", ".DS_Store", ".next/x", ".gradle/x", "DerivedData/x", "my env/pyvenv.cfg",
                   "my env/lib/x.py", "target/CACHEDIR.TAG", "target/x", "dist/page.html", "build/page.html", "a.txt")
        self.assertEqual(self.out(), {x: "made" for x in ("node_modules/", "web/node_modules/", "__pycache__/", ".DS_Store", ".next/", ".gradle/", "DerivedData/",
                                                         "my env/", "target/")})
        self.assertEqual(new_folder.look(self.shop).paths, (".gitignore", "a.txt", "build/page.html", "dist/page.html"))

    def test_a_file_over_50_mb_stays_out_and_no_other_one(self):
        for name, size in (("[1] a*b?.mov ", 50_000_001), ("films/two\nlines.mov", 50_000_001), ("films/fits.mov", 50_000_000)):
            self.write(name)
            os.truncate(self.shop / name, size)
        self.write("1 a-b-.mov ", "copy/[1] a*b?.mov ")
        self.assertEqual(self.out(), {"[1] a*b?.mov ": "large", "films/two\nlines.mov": "large"})
        (self.shop / "films/fits.mov").unlink()
        self.first_commit()
        self.assertEqual(self.committed(), [".gitignore", "1 a-b-.mov ", "copy/[1] a*b?.mov "])
        self.assert_clean()

    def test_what_the_persons_own_gitignore_says_counts_more(self):
        self.write("keep.pem", "other.pem", "notes/diary.txt", "a.txt")
        (self.shop / ".gitignore").write_text("notes/\n!keep.pem")
        self.assertEqual(self.out(), {"other.pem": "secret"}, "what they leave out themselves is no news to them")
        self.first_commit()
        self.assertEqual(self.committed(), [".gitignore", "a.txt", "keep.pem"])
        self.assertRegex((self.shop / ".gitignore").read_text(), r"\A# .+\n\*\.pem\n\nnotes/\n!keep\.pem\Z")

    def test_a_gitignore_that_begins_with_the_mark_of_some_editors_still_leaves_out_what_it_did(self):
        self.write("notes/diary.txt", ".env", "a.txt")
        (self.shop / ".gitignore").write_bytes(b"\xef\xbb\xbfnotes/\n")
        self.first_commit()
        self.assertEqual((self.committed(), (self.shop / ".gitignore").read_bytes()[:4]), ([".gitignore", "a.txt"], b"\xef\xbb\xbf#"))
        self.assert_clean()

    def test_what_sia_may_not_read_is_named_and_nothing_is_made(self):
        for closed in ("notes", "a.txt"):
            with self.subTest(closed):
                self.write("notes/diary.txt", "a.txt", ".env")
                (self.shop / closed).chmod(0)
                self.addCleanup((self.shop / closed).chmod, 0o755)
                before = sorted(os.listdir(self.shop))
                self.assertRegex(self.first_commit(expect=2), rf"SIA cannot read all of .+{re.escape(closed)}.+ name it in \.gitignore when")
                self.assertEqual(sorted(os.listdir(self.shop)), before)
                (self.shop / ".gitignore").write_text(f"{closed}\n")
                self.assertEqual(self.out(), {".env": "secret"})
                (self.shop / ".gitignore").unlink()
                (self.shop / closed).chmod(0o755)

    def test_what_the_project_takes_back_from_such_a_folder_goes_in(self):
        self.write(*(f"{at}/node_modules/{name}/index.js" for at in ("web", "a [b]/c", "api") for name in ("dep", "mine")))
        for at in ("web", "a [b]"):
            (self.shop / at / ".gitignore").write_text("node_modules/*\n!node_modules/mine/\n")
        (self.shop / "a [b]/.gitignore").write_text("**/node_modules/*\n!**/node_modules/mine/\n")
        self.assertEqual(self.out(), {"api/node_modules/": "made"})
        self.first_commit()
        self.assertEqual([x for x in self.committed() if "node_modules" in x], ["a [b]/c/node_modules/mine/index.js", "web/node_modules/mine/index.js"])
        self.assert_clean()

    def test_what_the_persons_git_leaves_out_everywhere_stays_out(self):
        self.write("diary.txt", "plan.txt", "draft.txt", "other.pem", "a.txt")
        git(self.shop, "init", "-q")
        (self.shop / ".git/info/exclude").write_text("draft.txt\n")
        home = self.home.path / "person"
        (home / ".config/git").mkdir(parents=True)
        (home / ".config/git/ignore").write_text("\n" * 60 + "diary.txt\n")
        with mock.patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": ""}), mock.patch.object(launcher, "HOME", home):
            holds = new_folder.look(self.shop)
            self.assertEqual((holds.paths, dict(holds.out)), ((".gitignore", "a.txt", "plan.txt"), {"other.pem": "secret"}))
            (home / "mine").write_text("plan.txt\n")
            (home / ".gitconfig").write_text("[core]\n\texcludesFile = ~/mine\n")
            self.assertEqual(new_folder.look(self.shop).paths, (".gitignore", "a.txt", "diary.txt"))

    def test_a_program_hears_how_much_goes_in_and_twenty_of_those_that_stay_out(self):
        self.write("a.txt", *(f"{n:02}/node_modules/x" for n in range(22)), "z/.env")
        said = self.asked()
        holds = said["holds"]
        self.assertEqual((said["needs"], holds["files"], len(holds["out"]), holds["more"]), ("commit", 2, 20, 3))
        self.assertEqual(holds["out"][:2], [{"path": "z/.env", "why": "secret"}, {"path": "00/node_modules/", "why": "made"}], "a secret is never among the rest")
        self.first_commit()
        self.assertEqual((self.committed(), holds["bytes"]), ([".gitignore", "a.txt"], sum((self.shop / x).stat().st_size for x in self.committed())))

    def test_a_folder_with_a_repository_of_its_own_in_it_is_refused_at_any_depth(self):
        self.write("a.txt", "node_modules/tool/x")
        git(self.shop, "init", "-q", "node_modules/tool")
        self.assertEqual(self.asked()["needs"], "commit", "nothing of it would go in")
        self.write("apps/web/site/a.txt")
        git(self.shop, "init", "-q", "apps/web/site")
        says = f"{self.shop} is not a git repository, and apps/web/site in it is a git repository of its own. Name the folder of one project."
        self.assertEqual((self.asked()["says"], self.first_commit(expect=2)), (says, says))
        self.assertFalse((self.shop / ".git").exists())

    def test_looking_and_making_start_no_program_of_the_folder_and_looking_changes_nothing(self):
        git(self.shop, "init", "-q")
        self.write("a.txt", ".env")
        now = self.trap(self.shop)
        before = now()
        self.assertEqual(self.asked()["needs"], "commit")
        self.assertEqual(now(), before)
        self.first_commit()
        now()


class TheFirstCommit(Case):
    def test_it_takes_in_what_was_said_and_the_project_can_be_connected(self):
        self.write("a.txt", "src/b.txt", ".env.local", "node_modules/x")
        line = re.search(r"^  sia (project first-commit .+)$", self.onboard(str(self.shop), expect=2), re.M)[1]
        self.assertEqual(line, f"project first-commit {self.shop}")
        self.assertEqual(self.first_commit(), f"The first commit of {self.shop} has 3 files. .env.local and node_modules/ stayed out, and .gitignore names them.")
        self.assertEqual(self.committed(), [".gitignore", "a.txt", "src/b.txt"])
        self.assertEqual(git(self.shop, "log", "--format=%D %an %cn %s"), "HEAD -> main SIA Kernel SIA Kernel First commit\n")
        self.assert_clean()
        self.write(".env.example")
        git(self.shop, "add", "-A")
        self.assertEqual(git(self.shop, "diff", "--cached", "--name-only"), ".env.example\n", "later the person's git keeps the same files out")
        self.assertEqual(self.asked()["needs"], "check")

    def test_a_link_that_leads_out_of_its_folder_stays_out(self):
        """SIA works on no project with one, and connecting would end there."""
        self.write("a.txt", "docs/b.txt")
        links = {"disk": str(self.home.path), "docs/beside": "../a.txt", "docs/up": "../../elsewhere", "in": "docs/b.txt", "docs/dots": "..b.txt"}
        for name, to in links.items():
            (self.shop / name).symlink_to(to)
        self.assertEqual(self.out(), {x: "link" for x in ("disk", "docs/beside", "docs/up")})
        self.assertIn("SIA leaves out disk, docs/beside and docs/up, as they are links that lead out of their folders.", new_folder.look(self.shop).told())
        self.first_commit()
        self.assertEqual(self.committed(), [".gitignore", "a.txt", "docs/b.txt", "docs/dots", "in"])
        self.assert_clean()
        self.onboard(str(self.shop), "--check", "true")

    def test_a_link_goes_in_as_a_link_also_when_what_it_names_is_not_there(self):
        self.write("src/a.txt")
        for name, to in (("file", "src/a.txt"), ("folder", "src"), ("later", "build/a.txt")):
            (self.shop / name).symlink_to(to)
        self.first_commit()
        entries = [x.split() for x in git(self.shop, "ls-tree", "-r", "HEAD").splitlines()]
        self.assertEqual([(mode, name) for mode, _, _, name in entries], [("120000", "file"), ("120000", "folder"), ("120000", "later"), ("100644", "src/a.txt")])
        self.assert_clean()

    def test_a_folder_that_has_a_commit_stays_as_it_is(self):
        self.write("a.txt")
        self.assertEqual(json.loads(self.first_commit("--json"))["made"], True)
        before = self.on_disk(self.shop)
        self.assertEqual(json.loads(self.first_commit("--json")), {"made": False, "says": f"{self.shop} has a commit already, so there is nothing to make."})
        self.assertEqual(self.on_disk(self.shop), before)

    def test_a_repository_with_commits_on_another_branch_gets_no_second_beginning(self):
        """Such as a clone from a server that calls main the branch to open, where all the work is on another one."""
        origin = self.workdir(self.home.path / "origin", {"a.txt": "one\n"})
        git(origin, "branch", "-m", "work/master")
        git(origin, "symbolic-ref", "HEAD", "refs/heads/main")
        self.shop.rmdir()
        git(self.home.path, "clone", "-q", str(origin), str(self.shop))
        before = self.on_disk(self.shop)
        said = self.first_commit(expect=2)
        self.assertIn("has the branch main open, which has no commit, and there are commits on origin/work/master. Open the branch that has your files first. "
                      f"Such as with `git -C {self.shop} switch --track origin/work/master`", said)
        self.assertEqual(self.on_disk(self.shop), before)
        subprocess.run(["sh", "-c", re.search("`(.+)`", said)[1]], check=True, capture_output=True)
        self.assertEqual(self.asked()["needs"], "check")
        git(self.shop, "remote", "set-head", "origin", "work/master")
        git(self.shop, "checkout", "-q", "--orphan", "anew")
        said = self.first_commit(expect=2)
        self.assertIn("there are commits on work/master, origin/work/master. Open", said)
        self.assertIn(" switch work/master`", said)

    def test_what_was_staged_before_goes_in_only_as_it_is_now(self):
        """On the branch that the person has open. A key staged by hand is the case that matters: git add -f, or before they wrote .gitignore."""
        self.write("a.txt", ".env")
        git(self.shop, "init", "-q", "-b", "trunk")
        git(self.shop, "add", "-f", "-A")
        self.first_commit()
        self.assertEqual((self.committed("trunk"), git(self.shop, "branch", "--show-current")), ([".gitignore", "a.txt"], "trunk\n"))
        self.assert_clean()

    def test_an_empty_folder_gets_an_empty_one(self):
        self.assertEqual(self.first_commit(), f"The first commit of {self.shop} has no files.")
        self.assertEqual((self.committed(), sorted(x.name for x in self.shop.iterdir())), ([], [".git"]))
        self.assert_clean()

    def test_a_first_commit_that_somebody_else_makes_meanwhile_stays(self):
        self.write("a.txt")
        git(self.shop, "init", "-q")
        with self.git_after(f"case \"$*\" in *update-ref*) {shutil.which('git')} -C {self.shop} commit -q --allow-empty -m theirs;; esac"):
            self.assertIn("Do this again", self.first_commit(expect=2))
        self.assertEqual(git(self.shop, "log", "--format=%s"), "theirs\n")
        self.assertIn("has a commit already", self.first_commit())

    def test_one_that_was_cut_off_anywhere_is_finished_by_the_next(self):
        for step in ("init", "hash-object", "write-tree", "commit-tree", "read-tree", "update-ref"):
            with self.subTest(step):
                self.shop = self.home.path / step
                self.shop.mkdir()
                self.write("a.txt", ".env", "keep.pem", "other.pem")
                (self.shop / ".gitignore").write_text("!keep.pem\n")
                with self.git_after(f"case \"$*\" in *' {step}'*) exit 97;; esac"):
                    self.first_commit(expect=2)
                self.assertEqual(self.asked()["needs"], "commit")
                self.first_commit()
                self.assertEqual((self.committed(), (self.shop / ".gitignore").read_text().count("#")), ([".gitignore", "a.txt", "keep.pem"], 1))
                self.assert_clean()

    def test_where_gitignore_cannot_be_written_nothing_changes(self):
        self.write("a.txt", ".env", "ignores")
        names = self.shop / ".gitignore"
        for make, back, why in ((names.mkdir, names.rmdir, "cannot be made"), (lambda: names.symlink_to("ignores"), names.unlink, "is a link, and git does not follow")):
            with self.subTest(why):
                make()
                before = self.on_disk(self.shop)
                self.assertIn(why, self.first_commit(expect=2))
                self.assertEqual((self.on_disk(self.shop), (self.shop / ".git").exists()), (before, False))
                back()

    @unittest.skipUnless(launcher.SYSTEM == "darwin", "only a Mac's git reads names so")
    def test_on_a_mac_a_name_with_an_accent_is_the_one_that_the_persons_git_reads(self):
        self.write("e\u0301te\u0301.txt")  # as older programs of a Mac write it
        self.assertEqual(self.k.config.raw()["github"], {"kind": "local"})
        new_folder.make(self.shop, new_folder.look(self.shop))
        self.assertEqual(self.committed(), ["\u00e9t\u00e9.txt"])
        self.assert_clean()

    def test_a_folder_that_sia_cannot_start_from_gets_none(self):
        self.write("work/a-0001/impl/x", "code/app/a.txt", folder=self.home.path)
        git(self.home.path, "init", "-q", "--bare", "bare")
        (self.home.path / "front/docs").mkdir()
        for folder, why in (("gone", "There is no folder"), ("bare", "is a bare git repository without a commit"), ("front/docs", "is inside the git repository"),
                            ("work/a-0001/impl", "is a folder that SIA works in")):
            with self.subTest(folder):
                at = self.home.path / folder
                before = at.exists() and self.on_disk(at)
                self.assertIn(why, self.first_commit(folder=at, expect=2))
                self.assertEqual(at.exists() and self.on_disk(at), before)
        with mock.patch.object(launcher, "HOME", self.home.path / "code/app"):
            self.assertIn("holds more than one project", self.asked(self.home.path / "code")["says"])


class WhatTestsIt(Case):
    def setUp(self) -> None:
        super().setUp()
        self.lacks = {"nosuchprogram"}  # of the programs that the tests could ask for
        has = mock.patch.object(sandbox_run, "has", side_effect=lambda k, program: program not in self.lacks)
        has.start()
        self.addCleanup(has.stop)

    def found(self, files: dict[str, str]) -> tuple[str, str] | None:
        """What SIA finds in a folder whose last commit has these files."""
        self.shop = self.home.path / f"shop {len(list(self.home.path.iterdir()))}"
        git(self.home.path, "init", "-q", str(self.shop))
        for name, text in files.items():
            self.write(name)
            (self.shop / name).write_text(text)
        git(self.shop, "add", "-A")
        git(self.shop, "commit", "-q", "--allow-empty", "-m", "one")
        said = self.asked()
        self.assertEqual(said["needs"], "check")
        return said["found"] and (said["found"]["check"], said["found"]["where"])

    def test_npm(self):
        def package(test: str, others: dict[str, str] = {}, **more) -> str:
            return json.dumps({"scripts": {"test": test, **others}, **more})
        works, needs = package("jest"), {"devDependencies": {"jest": "1"}}
        for files, check in (({}, "npm test"), ({"package-lock.json": ""}, "npm ci && npm test"), ({"pnpm-lock.yaml": ""}, "pnpm install --frozen-lockfile && pnpm test"),
                             ({"yarn.lock": ""}, "yarn install --frozen-lockfile && yarn test"), ({"package.json": package("jest", **needs)}, "npm install && npm test")):
            with self.subTest(files):
                self.assertEqual(self.found({"package.json": works, "Makefile": "test:\n\tgo\n", **files}), (check, "package.json"))
        for asks in ("react-scripts test", "craco test", "react-app-rewired test --passWithNoTests", "npm run unit"):
            with self.subTest(asks):
                self.assertEqual(self.found({"package.json": package(asks, {"unit": "react-scripts test"}, **needs), "package-lock.json": ""}), ("npm ci && CI=true npm test", "package.json"))
        for ends in ("jest --watchAll=false", "ng test --watch=false", "karma start --single-run", "echo 'now: unit' && mocha", "echo it's", "jest -w 4", "jest -t 'a; echo b'",
                     "npm run lint && npm run unit -- --watch=false", "npm run gone"):
            with self.subTest(ends):
                self.assertEqual(self.found({"package.json": package(ends, {"lint": "eslint . || true", "unit": "ng test"})}), ("npm test", "package.json"))
        for none in ('echo "Error: no test specified" && exit 1', "echo 'no tests yet'; exit 0", 'echo "Tests & checks: none; sorry" || true', "echo none >&2", "(printf none)", ":", "exit",
                     "jest --watch", "jest --watch=true", "tsc && jest --watchAll", "mocha -w", "tsc -p . -w", "vitest watch", "ng test", "karma start", "nodemon --exec mocha", "cypress open", "vitest --ui",
                     "jest || true", "jest ; exit 0", "jest || echo 'it failed'", "npm run says", "yarn run all"):
            with self.subTest(none):
                self.assertIsNone(self.found({"package.json": package(none, {"says": "echo none yet", "all": "pnpm run unit", "unit": "node --test --watch"}, **needs)}))
        self.assertIsNone(self.found({"package.json": json.dumps({"name": "shop"})}))

    def test_make(self):
        for text, check in (("all: a.o\n\ntest: all\n\t./run\n", "make test"), ("lint check:: all\n", "make check"), ("check:\n\tgo\ntest:; go\n", "make test"),
                            ("test:\n# first\n\n\t@echo now\n\t@go\n", "make test"), ("test:\ntest: unit\n", "make test"),
                            (".PHONY: test\ntest := unit\nsay test\nall:\n\techo test: no\ntest-all: all\n", None),
                            ("test:\n\t@echo none yet\n\t-go\n\t# go\nall:\n\tgo\n", None), ("test: # unit\ntest: FLAGS = -g\n", None),
                            ("test: a\na: b\nb:\n\tgo\n", "make test"), ("test: a\na: test\n\t@echo done\n", None), ("test: ; @echo none yet\n", None), ("test:\n\tgo || true\n", None)):
            with self.subTest(text):
                self.assertEqual(self.found({"Makefile": text, "Cargo.toml": "", "a.rs": ""}), (check, "Makefile") if check else ("cargo test --workspace", "Cargo.toml"))
        for name in ("test", "Test/a.txt"):  # what has the name of the target is up to date for make
            self.assertIsNone(self.found({"Makefile": "test:\n\tgo\n", name: ""}))
            self.assertEqual(self.found({"Makefile": ".PHONY: all test\ntest:\n\tgo\n", name: ""}), ("make test", "Makefile"))
        for file in ("makefile", "GNUmakefile"):
            self.assertEqual(self.found({file: "test:\n\tgo\n"}), ("make test", file))

    ENV = "python3 -m venv .venv && .venv/bin/pip install -q {} && .venv/bin/python "

    def test_pytest(self):
        case = "from unittest import TestCase\nclass B(TestCase):\n    def test_a(self): pass\n"
        for files, needs, where in (
                ({"pyproject.toml": "[tool.pytest.ini_options]\n"}, "pytest", "pyproject.toml"), ({"setup.cfg": "[tool:pytest]\n"}, "pytest", "setup.cfg"),
                ({"tox.ini": "[pytest]\n"}, "pytest", "tox.ini"), ({"pytest.ini": ""}, "pytest", "pytest.ini"), ({"conftest.py": ""}, "pytest", "conftest.py"),
                ({"tests/conftest.py": ""}, "pytest", "tests/conftest.py"), ({"requirements-dev.txt": "pytest\n"}, "-r requirements-dev.txt", "requirements-dev.txt"),
                ({"requirements.txt": "flask\npytest>=8\n", "pyproject.toml": "pytest"}, "-r requirements.txt", "requirements.txt"),
                ({"requirements.txt": "flask\n", "requirements-dev.txt": "pytest\n"}, "-r requirements.txt -r requirements-dev.txt", "requirements-dev.txt"),
                ({"requirements.txt": "flask\n", "pytest.ini": ""}, "-r requirements.txt pytest", "pytest.ini"),
                ({"pyproject.toml": "[project]\ndependencies = [\n  'flask'\n]\n[dependency-groups]\ndev = ['pytest']\n"}, ". pytest", "pyproject.toml"),
                ({"pyproject.toml": "[project]\ndependencies = [ ]\n", "src/a.py": "", "test_b.py": "def test_b(): pass\n"}, ". pytest", "test_b.py"),
                ({"pyproject.toml": "[project]\ndependencies = []\n", "test_b.py": "class TestB:\n    def test_b(self): pass\n"}, "pytest", "test_b.py"),
                ({"test_b.py": f"{case}def test_b(): pass\n"}, "pytest", "test_b.py"), ({"test_b.py": f"import pytest\n{case}"}, "pytest", "test_b.py"),
                ({"b_test.py": case}, "pytest", "b_test.py"),
                ({"setup.py": "", "tests/unit/b_test.py": "async def test_b(): pass\n"}, ". pytest", "tests/unit/b_test.py"),
                ({**{f"tests/test_{n}.py": case for n in range(12)}, "tests/test_z.py": "def test_b(): pass\n"}, "pytest", "tests/test_z.py"),
                ({"requirements/base.txt": "flask\n", "requirements/dev.txt": "-r base.txt\npytest\n"}, "-r requirements/dev.txt", "requirements/dev.txt"),
                ({"pyproject.toml": "[project]\n", "src/a/tests/conftest.py": ""}, ". pytest", "src/a/tests/conftest.py")):
            with self.subTest(files):
                self.assertEqual(self.found({"test_a.py": "", **files}), (self.ENV.format(needs) + "-m pytest", where))

    def test_a_python_project_whose_packages_another_tool_installs(self):
        for lock, tool, check in (("uv.lock", "uv", "uv run python -m pytest"), ("poetry.lock", "poetry", "poetry install && poetry run python -m pytest"),
                                  ("Pipfile.lock", "pipenv", "pipenv sync --dev && pipenv run python -m pytest")):
            with self.subTest(lock):
                self.lacks = set()
                self.assertEqual(self.found({lock: "", "pytest.ini": ""}), (check, "pytest.ini"))
                self.lacks = {tool}
                self.assertEqual(self.found({lock: "", "pytest.ini": ""}), (self.ENV.format("pytest") + "-m pytest", "pytest.ini"))

    def test_django(self):
        app = {"manage.py": "", "requirements.txt": "django\n", "shop/__init__.py": ""}
        test = "from django.test import TestCase\nclass A(TestCase):\n    def test_a(self): pass\n"
        for file in ("shop/tests.py", "shop/tests/test_cart.py"):
            self.assertEqual(self.found({**app, "shop/tests/__init__.py": "", file: test}), (self.ENV.format("-r requirements.txt") + "manage.py test", file))
        self.assertIsNone(self.found({**app, file: test}), "Django does not go into a folder that is no package")
        self.assertIsNone(self.found({**app, "shop/tests.py": "from django.test import TestCase\n\n# Create your tests here.\n"}))

    def test_unittest_in_the_form_that_finds_the_tests(self):
        """Each command runs, as only that says whether unittest goes into the folder."""
        one = "import unittest\nclass A(unittest.TestCase):\n    def test_a(self): pass\n"
        for files, where, count in (({"test_a.py": one}, "test_a.py", [1]), ({"tests/test_a.py": one, "a.txt": ""}, "tests/test_a.py", [1]),
                                    ({"tests/__init__.py": "", "tests/unit/__init__.py": "", "tests/unit/test_a.py": one}, "tests/unit/test_a.py", [1]),
                                    ({"tests/unit/test_a.py": one}, "tests/unit/test_a.py", [1]), ({"tests/__init__.py": "", "tests/unit/test_a.py": one}, "tests/unit/test_a.py", [1]),
                                    ({"test/test_a.py": one, "test/my unit/test_b.py": one}, "test/my unit/test_b.py", [1, 1]),
                                    ({"test_a.py": one, "tests/test_b.py": one, "tests/test_c.py": one}, "test_a.py", [1, 2])):
            with self.subTest(files):
                check, says = self.found(files)
                ran = subprocess.run(["sh", "-ec", check], cwd=self.shop, capture_output=True, text=True)
                self.assertEqual((says, [int(n) for n in re.findall(r"^Ran (\d+) test", ran.stderr, re.M)], ran.returncode), (where, count, 0), check + ran.stderr)
        self.assertEqual(self.found({"test_a.py": one, "requirements.txt": "flask\n# pytest later\n"}), (self.ENV.format("-r requirements.txt") + "-m unittest", "test_a.py"))
        for file, text in (("test-a.py", one), ("test.py", "print('sent')\n"), ("a_test.py", "import unittest\n"), ("tests/data.py", one), ("testing.py", "def test_a(): pass\n")):
            self.assertIsNone(self.found({file: text}), "nothing finds a test there")
        for why, files in (("no command for the top fits", {"back/requirements.txt": "", "back/tests/test_a.py": one}), ("not all of them are read", {f"test_{n}.py": one for n in range(41)}),
                           ("nobody reads so long a command", {f"tests/{n}/test_a.py": one for n in "abcd"}), ("not the project's own", {"a.py": "", "vendor/b/test_a.py": one})):
            self.assertIsNone(self.found(files), why)

    def test_other_languages_and_none(self):
        for file, tests, check in (("Cargo.toml", "src/a.rs", "cargo test --workspace"), ("go.mod", "a/b/c_test.go", "go test ./..."), ("Package.swift", "Tests/A/a.swift", "swift test")):
            self.assertEqual(self.found({file: "", tests: ""}), (check, file))
            self.assertIsNone(self.found({file: "", "a.go": "", f"vendor/{tests}": ""}), "there are no tests yet")
        self.lacks |= {"swift"}
        self.assertIsNone(self.found({file: "", tests: ""}), "SIA would not take a command whose program is not there")
        self.assertIsNone(self.found({"README.md": "test it by hand\n"}))
        (self.shop / "test_a.py").write_text("def test_a(): pass\n# in no commit yet\n")
        self.assertIsNone(self.asked()["found"], "SIA works with what git holds")
        self.assertIsNone(self.asked(check="nosuchprogram")["found"])

    def test_while_a_project_has_no_tests_sia_says_what_would_fit_by_now(self):
        self.assertIsNone(self.found({"a.txt": ""}))
        folder = self.shop
        self.assertEqual(self.k.onboard(str(folder), check="true")[0], 0)
        self.assertIsNone(self.asked()["found"])
        self.write("package.json", folder=folder)
        (folder / "package.json").write_text(json.dumps({"scripts": {"test": "node --test"}}))
        git(folder, "add", "-A")
        git(folder, "commit", "-q", "-m", "two")
        said = self.asked()
        self.assertEqual((said["needs"], said["found"]), ("", {"check": "npm test", "where": "package.json"}))
        self.assertIsNone(self.asked(said["repo"])["found"], "by its name SIA's own copy is asked, which takes the new commit with the next piece of work")
        self.assertEqual(self.k.onboard(str(folder), check="npm test")[0], 0)
        self.assertNotIn("found", self.asked())
        self.found({"package.json": json.dumps({"scripts": {"test": "node --test"}})})
        self.assertEqual(self.k.onboard(str(self.shop), check="true")[0], 0)
        said = self.asked()
        self.assertEqual(self.asked(said["repo"])["found"], said["found"])
        self.assertIsNotNone(said["found"])

    def test_what_sia_cannot_read_is_no_reason_to_refuse(self):
        self.assertIsNone(self.found({"package.json": "{", "go.mod": ""}))

    def test_a_repository_on_github_is_looked_at_on_its_default_branch(self):
        (self.home.kernel / "config.json").write_text(json.dumps({**self.raw(), "github": {"kind": "fake"}}))
        self.k = Kernel(self.home.path)
        self.seed({"go.mod": "", "Makefile": "check:\n\tgo\n"}, name="sia-front", branch="trunk")
        self.seed({"Cargo.toml": "", "src/a.rs": ""}, name="sia-front", branch="old")
        git(self.remote("sia-front"), "symbolic-ref", "HEAD", "refs/heads/trunk")
        self.project_gh("sia-front").put_file("Makefile", "check:\n\tgo\n", "trunk")
        self.assertEqual(self.asked("someone/sia-front")["found"], {"check": "make check", "where": "Makefile"})
        self.assertEqual(self.asked("someone/sia-front", branch="old")["found"], {"check": "cargo test --workspace", "where": "Cargo.toml"})
        for broken in ("files", "read_file"):
            with self.subTest(broken), mock.patch("kernel.github_channel.time.sleep"):
                gh = self.project_gh("sia-front")
                gh._write({**gh._load(), "fail": {broken: -1}})
                said = self.asked("someone/sia-front")
                self.assertEqual((said["needs"], said["found"]), ("check", None))


class AtATerminal(test_start.Case):
    """`sia start`: the two things that a person who does not know git, or has no tests, is asked."""
    FIRST = "Make this first commit?"

    def shop(self, **files: str) -> Path:
        folder = self.person / "shop"
        folder.mkdir()
        for name, text in {"a.txt": "a\n", ".env": "KEY=1\n"}.items():
            (folder / name).write_text(text)
        return folder

    def test_the_first_commit_is_made_on_a_yes_and_enter_means_no_tests(self):
        folder = self.shop()
        before = test_start.tree(folder)
        code, out = self.start("start", str(folder), answers=[(self.FIRST, "n")])
        self.assertEqual((code, test_start.tree(folder), self.home.exists()), (runs.EXIT_PAUSED, before, False), out)
        said = " ".join(out.split())
        self.assertIn("The first commit would have 2 files. SIA leaves out .env, as it can hold a secret.", said)
        self.assertEqual(self.to_go_on(out), ["start", str(folder)])
        code, out = self.start(answers=[*self.answered(*test_start.HOME), (test_start.FOLDER, str(folder)), (self.FIRST, "n")])
        self.assertEqual((code, test_start.tree(folder)), (runs.EXIT_PAUSED, before), out)
        self.assertEqual((self.to_go_on(out), self.printed(out, "by itself")), (["start", str(folder)], ["project", "first-commit", str(folder)]))
        code, out = self.start("start", str(folder), answers=[(self.FIRST, "y"), ("Enter if it has no tests yet", ""), (test_start.CONNECT, "y")])
        self.assertEqual((code, self.raw()["projects"]["shop"]["check"], self.raw()["projects"]["shop"]["saves"]), (runs.EXIT_OK, ["true"], True), out)
        said = " ".join(out.split())
        told = f"{projects.SAVES}. It works from the newest version. Your files change only when you say so"
        self.assertEqual((said.count(told), said.index(told) < said.index("SIA tests each change with one command")), (1, True), "before the first question, and only there")
        self.assertIn("SIA makes these changes: - Will do: ", said)
        self.assertIn(f"- Will do: {projects.SAVES}. Undo: `sia project saves shop no`", said)
        self.assertEqual(self.git(folder, "ls-files").split(), [".gitignore", "a.txt"])

    def test_enter_takes_the_command_that_sia_found(self):
        code, out = self.start(answers=[*self.answered(*test_start.HOME, test_start.FOLDER), ("going by test_app.py", ""), (test_start.CONNECT, "y")])
        self.assertEqual((code, self.raw()["projects"]["my-app"]["check"]), (runs.EXIT_OK, ["python3", "-m", "unittest"]), out)


if __name__ == "__main__":
    unittest.main()
