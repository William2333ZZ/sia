"""Line packages: install a Line from outside and put it in each project Run's workspace (ADR-0030)."""

import json
import os
import shutil
import sys
from pathlib import Path

from kernel import line_packages, projects, query, supervisor, workflow_host
from tests.linux_pretend import pretend_linux
from tests.test_orchestration import SMALL_WORKFLOW
from tests.test_parallel import impl_writes
from tests.test_projects import Case as ProjectCase

# A SIA that knows Lines: wrap the real seed Workflow and bring line back; {extra} adds more.
AWARE = """
import contextlib, io, json, os, runpy, sys
given = json.load(sys.stdin)
line = given.pop("line", None)
for h in given["history"]:
    h.pop("station", None)
out = io.StringIO()
sys.stdin = io.StringIO(json.dumps(given))
with contextlib.redirect_stdout(out):
    try:
        runpy.run_module("sia.real_orchestrate", run_name="__main__")
    except SystemExit:
        pass
step = json.loads(out.getvalue().strip().splitlines()[-1])
if line:
    step["line"] = line["name"]
    if "next" in step:
        step["next"]["station"] = {station!r}
        step["next"]["prompt"] += " tools: " + ",".join(sorted(os.listdir(line["dir"])))
print(json.dumps(step, ensure_ascii=False))
"""


class Case(ProjectCase):
    def package(self, files=None, name="pages") -> Path:
        src = self.home.path / "package"
        shutil.rmtree(src, ignore_errors=True)
        for rel, text in {"definition.json": json.dumps({"name": name}), **(files or {})}.items():
            f = src / "line" / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        return src

    def install(self, src):
        return self.home.sia("line", "install", str(src))

    def config(self, **extra):
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), **extra}, ensure_ascii=False))


class Installing(Case):
    def test_install_again_and_back(self):
        self.home.setup({}, parallel=1)
        r = self.install(self.package({"tools/a.sh": "1"}))
        self.assertIn("Line pages, copy 1", r.stdout, r.stderr)
        self.assertIn("It was not installed again", self.install(self.package({"tools/a.sh": "1"})).stdout)
        tool = self.package({"tools/a.sh": "1"}) / "line/tools/a.sh"
        os.chmod(tool, 0o755)
        self.assertIn("copy 2", self.install(tool.parents[2]).stdout, "whether it can run counts as content too")
        self.assertIn("copy 3", self.install(self.package({"tools/a.sh": "2"})).stdout)
        self.assertIn("pages: copy 3", self.home.sia("line", "list").stdout)
        self.assertIn("back to copy 2", self.home.sia("line", "back", "pages").stdout)
        self.assertIn("copy 3", self.install(self.package({"tools/a.sh": "2"})).stdout, "a copy rolled back from and installed again keeps its number")
        for n in (2, 1):
            self.assertIn(f"back to copy {n}", self.home.sia("line", "back", "pages").stdout)
        self.assertEqual(self.home.sia("line", "back", "pages").returncode, 2)
        self.assertEqual(self.home.sia("line", "back", "../pages").returncode, 2)
        files = line_packages.line_files(supervisor.Kernel(self.home.path), "pages", 2)
        self.assertTrue(os.access(files / "tools/a.sh", os.X_OK))

    def test_what_is_refused_leaves_nothing(self):
        self.home.setup({}, parallel=1)
        linked = self.package()
        (linked / "line" / "x").symlink_to("/etc/passwd")
        self.assert_refused(linked)
        self.assert_refused(self.package({"big": "x" * (5 * 1024 * 1024)}))
        for name in ("Pages", "../x", "", "a" * 41, 3, None):
            self.assert_refused(self.package(name=name))
        self.assert_refused(self.package({"definition.json": "[]"}))
        self.assert_refused(self.home.path / "nothing")
        whole = self.package()
        (whole / "line").rename(whole / "real")
        (whole / "line").symlink_to(whole / "real")
        self.assert_refused(whole)

    def assert_refused(self, src):
        r = self.install(src)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("Not installed", r.stdout)
        root = self.home.kernel / "lines"
        self.assertEqual([x.name for x in root.glob("*")] if root.exists() else [], [x for x in (".lock",) if root.exists()])


class OnLinux(Case):
    def setUp(self):
        super().setUp()
        pretend_linux(self)

    def sia_code(self, station="draw") -> Path:
        code = self.home.path / "code" / "sia"
        shutil.copytree(SMALL_WORKFLOW, code, ignore=shutil.ignore_patterns("__pycache__"))
        (code / "orchestrate.py").rename(code / "real_orchestrate.py")
        (code / "orchestrate.py").write_text(AWARE.replace("{station!r}", repr(station)))
        return code


class Running(OnLinux):
    def go(self, implementer=None, code=None, line="pages", check="sh ../line/tools/check.sh", goal=None):
        self.home.setup({1: implementer or impl_writes({"app.txt": "hi\n"})}, parallel=1, code_dir=code)
        self.install(self.package({"tools/check.sh": "test -f app.txt"}))
        self.seed({"README.md": "front end\n"})
        self.register(check=check)
        if goal:
            self.assertEqual(self.home.sia("project", "goal", "front", goal).returncode, 0)
        self.config(**({"line": line} if line else {}))
        self.file_for()
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_the_line_is_in_place_and_the_check_may_use_it(self):
        self.go(code=self.sia_code())
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(a["line"], {"name": "pages", "number": 1})
        self.assertTrue((Path(a["workspace"]) / "line" / "definition.json").is_file())
        calls = self.home.events("call_started")
        self.assertTrue(calls and all(e["station"] == "draw" for e in calls))
        self.assertTrue(all("definition.json,tools" in c["prompt"] for c in self.home.calls()), "the directory the instances see")
        self.assertTrue(all(h["station"] == "draw" for h in a["history"] if "role" in h and "kernel" not in h))
        self.assertEqual(self.home.events("project_started")[0]["line"], a["line"])
        self.assertFalse((Path(a["workspace"]) / "goal.md").exists(), "a project with no goal gets none")

    def test_the_project_goal_is_beside_the_line(self):
        reads = impl_writes({"app.txt": "hi\n"})
        reads["turns"][1]["run"] = [["cat", "../goal.md"]]
        self.go(reads, code=self.sia_code(), goal="Pages that never lie.")
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        ran = [(r["code"], r["tail"]) for c in self.home.calls() for r in c.get("ran", [])]
        self.assertEqual(ran, [(0, "Pages that never lie.\n")], "the implementer reads it as ../goal.md")

    def test_a_sia_that_does_not_know_lines_fails_the_run(self):
        self.go()
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "failed")
        self.assertIn("did not bring it back", a["reason"])
        self.assertEqual(a["calls"], [])

    def test_handed_back_work_still_has_it(self):
        wrong = {**impl_writes({"other.txt": "x\n"}), "when_prompt": {"Kernel note: a check failed": {"turns": [
            {"write_files": {"app.txt": "x\n"}, "commit": "add it", "result": {"handoff": "review"}},
            {"result": {"done": "done"}}]}}}
        self.go(wrong, code=self.sia_code(), goal="Pages that never lie.")
        (a,) = self.home.attempts()
        self.assertEqual((a["status"], a["merge_rounds"]), ("succeeded", 1), a["reason"])
        self.assertTrue((Path(a["workspace"]) / "line" / "tools" / "check.sh").is_file())
        self.assertEqual((Path(a["workspace"]) / "goal.md").read_text(), "Pages that never lie.\n")

    def test_an_odd_station_is_dropped(self):
        self.go(code=self.sia_code(station="../X"))
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertFalse(any("station" in e for e in self.home.events("call_started")))

    def test_a_new_package_does_not_change_a_run_already_under_way(self):
        package = self.home.path / "package"
        self.go({"run": [[sys.executable, "-c", "pass"]], **impl_writes({"app.txt": "hi\n"})}, code=self.sia_code())
        (a,) = self.home.attempts()
        k = supervisor.Kernel(self.home.path)
        (package / "line" / "tools" / "new.sh").write_text("x")
        self.assertIn("copy 2", self.install(package).stdout)
        ws = self.home.path / "again"
        ws.mkdir()
        line_packages.put_line(k, a, ws)
        self.assertEqual(sorted(x.name for x in (ws / "line" / "tools").iterdir()), ["check.sh"])

    def test_written_but_not_installed_is_not_dispatched(self):
        for line, said in (("other", "is not installed yet"), ("../x", "must be a Line's name")):
            with self.subTest(line):
                self.setUp()
                self.go(line=line)
                self.assertEqual(self.home.attempts(), [])
                self.assertIn(said, self.home.sia("status", "--all").stdout)

    def test_without_a_line_nothing_changes(self):
        self.go(line=None, check="test -f app.txt")
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertNotIn("line", a)
        self.assertFalse((Path(a["workspace"]) / "line").exists())
        self.assertNotIn("line", workflow_host.orchestrator_input(a))
        self.assertFalse(any("station" in e or "line" in e for e in self.home.events()
                             if e["event"] != "line_installed"))
        out = workflow_host.sanitize_next(a, {"role": "implementer", "prompt": "x", "station": "draw"})
        self.assertEqual(sorted(out), ["prompt", "role", "step"])

    def test_sia_itself_does_not_use_it(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=1)
        self.install(self.package())
        self.config(line="pages")
        self.home.file_and_approve(title="an Order of SIA's own", body="Acceptance: there is sia/x.py.")
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(self.home.store().current(), 2, self.home.attempts()[0]["reason"])
        self.assertNotIn("line", self.home.attempts()[0])


class OwnLine(OnLinux):
    """Each project may name its own Line; the home's "line" stays the default for projects that name none."""

    def two_projects(self, implementers=None):
        self.home.setup(implementers or {1: impl_writes({"app.txt": "hi\n"}), 2: impl_writes({"app.txt": "hi\n"})},
                        parallel=1, code_dir=self.sia_code())
        for name in ("pages", "forms"):
            self.install(self.package({"tools/check.sh": "test -f app.txt"}, name=name))
        for name in ("front", "back"):
            self.seed({"README.md": f"{name}\n"}, name=name)
            r = self.home.sia("project", "add", name, f"someone/sia-{name}", "--check", "sh ../line/tools/check.sh")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.config(line="pages")

    def set_line(self, project, *line):
        return self.home.sia("project", "line", project, *line)

    def registration(self, project):
        return json.loads((self.home.kernel / "config.json").read_text())["projects"][project]

    def test_two_projects_run_on_two_lines_in_one_home(self):
        self.two_projects()
        r = self.set_line("back", "forms")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.file_for("front")
        self.file_for("back")
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        runs = {a["project"]["name"]: a for a in self.home.attempts()}
        for name, line in (("front", "pages"), ("back", "forms")):
            self.assertEqual(runs[name]["status"], "succeeded", runs[name]["reason"])
            self.assertEqual(runs[name]["line"], {"name": line, "number": 1})
        listed = self.home.sia("line", "list").stdout
        self.assertIn("forms: copy 1", listed)
        self.assertIn("back", listed.split("forms: ")[1])
        self.assertIn("Line forms", self.home.sia("project", "list").stdout)

    def test_a_line_change_leaves_a_run_under_way_on_its_line(self):
        self.two_projects()
        self.set_line("back", "forms")
        gh = self.project_gh("back")
        data = gh._load()
        data["fail"] = {"git_remote": -1}  # cut off: the Run stops before it has fetched anything
        gh._write(data)
        self.file_for("back")
        self.home.sia("serve", "--until-idle", timeout=300)
        (a,) = self.home.attempts()
        self.assertEqual((a["status"], a["line"]["name"]), ("stopped", "forms"), a["reason"])
        self.assertEqual(self.set_line("back", "pages").returncode, 0)
        data["fail"] = {}
        gh._write(data)
        r = self.home.sia("resume", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        (a,) = self.home.attempts()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual(a["line"]["name"], "forms")
        defn = json.loads((Path(a["workspace"]) / "line" / "definition.json").read_text())
        self.assertEqual(defn["name"], "forms")

    def test_a_project_whose_line_is_gone_waits_and_the_others_go_on(self):
        self.two_projects()
        self.set_line("back", "forms")
        shutil.rmtree(self.home.kernel / "lines" / "forms")
        self.file_for("front")
        self.file_for("back")
        r = self.home.sia("serve", "--until-idle", timeout=300)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual([a["project"]["name"] for a in self.home.attempts()], ["front"])
        self.assertIn("Project back's Line forms is not installed yet", self.home.sia("status", "--all").stdout)

    def test_setting_and_clearing_a_project_line(self):
        self.two_projects()
        before = self.registration("back")
        r = self.set_line("back", "nothing")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("was ever installed", r.stdout)
        self.assertEqual(self.set_line("nobody", "forms").returncode, 2)
        self.assertEqual(self.registration("back"), before)
        self.assertEqual(self.set_line("back", "forms").returncode, 0)
        r = self.home.sia("project", "add", "back", "someone/sia-back", "--check", "sh ../line/tools/check.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.registration("back")["line"], "forms", "registering again keeps the project's Line")
        r = self.set_line("back")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("pages", r.stdout)
        self.assertNotIn("line", self.registration("back"))
        self.assertEqual(self.home.events("project_line_set")[-1]["line"], None)

    def test_a_malformed_project_line_is_a_registry_problem(self):
        for line in ("../x", "Pages", 3, ""):
            with self.subTest(line):
                _, problem = projects.registry({"projects": {"a": {"repo": "a/b", "check": ["x"], "line": line}}})
                self.assertIn("line", problem)


class WhatSiaIsTold(Case):
    """`sia lines` is a command of SIA's own part. The Kernel tells it which Lines there are, and who uses them."""

    def told(self):
        return [(x.name, x.projects, dict(x.files)) for x in query.lines(self.home.path)]

    def on(self, **line_of):
        self.config(projects={name: {"repo": f"someone/{name}", "check": ["true"], **({"line": line} if line else {})} for name, line in line_of.items()})

    def test_the_lines_of_the_home_and_their_projects(self):
        self.home.setup({}, parallel=1)
        self.assertEqual(self.told(), [(None, (), {})])
        station = {"stations/draw.json": '{"name": "draw"}'}
        self.install(self.package({**station, "tools/data.json": "[]", "tools/a.sh": "x"}))
        self.on(front="pages", back=None, lost="forms")
        pages = ("pages", ("front",), {"definition.json": '{"name": "pages"}', **station})
        self.assertEqual(self.told(), [(None, ("back",), {}), ("forms", ("lost",), {}), pages])
        self.config(line="pages")
        self.assertEqual(self.told(), [(None, (), {}), ("forms", ("lost",), {}), ("pages", ("back", "front"), pages[2])])

    def test_settings_in_a_wrong_form_do_not_stop_a_command(self):
        self.home.setup({}, parallel=1)
        self.on(back=None)
        for line in (["x"], 5, "../versions", ""):
            with self.subTest(line):
                self.config(line=line)
                self.assertEqual(self.told(), [(None, (), {}), (str(line), ("back",), {})])
        self.config(projects={"back": 5})
        self.assertEqual(self.told(), [(None, (), {})])


if __name__ == "__main__":
    import unittest
    unittest.main()
