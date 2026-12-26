"""`sia lines` tests: list and detail from the Kernel's `lines` data, package judging, edge cases."""

import json
import re
import unittest

from sia.tests.test_commands import VERSIONS, run_entry

CJK = re.compile(r"[\u3000-\u9fff]")
FORBIDDEN = re.compile(r"\b(?:agents?|roles?|skills?)\b", re.I)


def web_definition(name="web", purpose="A front-end change, looked at in a browser before it goes out.",
                   nodes=None):
    if nodes is None:
        nodes = [
            {"id": "build", "kind": "agent", "station": "implement", "produces": ["work_product"]},
            {"id": "review", "kind": "agent", "station": "review", "needs": ["build"],
             "reject_to": "build", "max_reworks": 2, "criteria": ["The report names what was looked at"]},
        ]
    return {"name": name, "purpose": purpose, "nodes": nodes}


def files_for(obj):
    return [["definition.json", json.dumps(obj, ensure_ascii=False)]]


def sample_data():
    return {"versions": VERSIONS, "lines": [
        {"name": None, "projects": ["my-app"], "files": []},
        {"name": "web", "projects": ["my-site"], "files": files_for(web_definition())},
    ]}


class Listing(unittest.TestCase):
    def test_lists_every_line_with_its_projects_and_stations_in_order(self):
        r = run_entry("lines", data=sample_data())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertIn("SIA has 2 Lines. Each issue goes down one of them, from station to station.", r.stdout)
        self.assertIn("default, for SIA itself and my-app", r.stdout)
        self.assertIn("web, for my-site", r.stdout)
        self.assertIn("Implement → Review → Check → Deliver", r.stdout)
        self.assertIn("Build → Review → Check → Deliver", r.stdout)
        self.assertLess(r.stdout.index("default, for"), r.stdout.index("web, for"))
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_a_line_no_project_uses_says_so(self):
        data = sample_data()
        data["lines"].append({"name": "spare", "projects": [], "files": []})
        out = run_entry("lines", data=data).stdout
        self.assertIn("spare, for no project", out)

    def test_default_line_alone_says_sia_itself(self):
        data = {"versions": VERSIONS, "lines": [{"name": None, "projects": [], "files": []}]}
        out = run_entry("lines", data=data).stdout
        self.assertIn("SIA has 1 Line.", out)
        self.assertIn("default, for SIA itself", out)

    def test_review_copy_gate_is_not_shown_as_a_station(self):
        nodes = [
            {"id": "build", "kind": "agent", "station": "implement", "produces": ["work_product"]},
            {"id": "review-copy", "kind": "gate", "role": "implementer", "needs": ["build"], "op": "review_copy"},
            {"id": "review", "kind": "agent", "station": "review", "needs": ["review-copy"],
             "reject_to": "build", "max_reworks": 2},
        ]
        data = {"versions": VERSIONS, "lines": [
            {"name": None, "projects": [], "files": []},
            {"name": "web", "projects": ["my-site"], "files": files_for(web_definition(nodes=nodes))},
        ]}
        out = run_entry("lines", "web", data=data).stdout
        self.assertIn("Build → Review → Check → Deliver", run_entry("lines", data=data).stdout)
        self.assertNotIn("review copy", out.lower())
        self.assertNotIn("Review copy", out)

    def test_no_chinese_and_no_words_about_agents_roles_or_skills(self):
        for argv in (("lines",), ("lines", "default"), ("lines", "web")):
            with self.subTest(argv=argv):
                out = run_entry(*argv, data=sample_data()).stdout
                self.assertIsNone(CJK.search(out), out)
                self.assertIsNone(FORBIDDEN.search(out), out)


class Detail(unittest.TestCase):
    def test_each_station_says_what_it_does(self):
        out = run_entry("lines", "web", data=sample_data()).stdout
        self.assertIn("web, for my-site", out)
        self.assertIn("A front-end change, looked at in a browser before it goes out.", out)
        self.assertIn("1. Build", out)
        self.assertIn("Makes the change in a sandbox, on its own copy.", out)
        self.assertIn("2. Review", out)
        self.assertIn("Reads the finished change without the notes from before. It cannot edit it.", out)
        self.assertIn("3. Check", out)
        self.assertIn("Runs the checks on exactly what will be delivered.", out)
        self.assertIn("4. Deliver", out)
        self.assertIn("Puts the change in place: as SIA's next version, or in the project.", out)
        positions = [out.index(f". {name}") for name in ("Build", "Review", "Check", "Deliver")]
        self.assertEqual(positions, sorted(positions))

    def test_review_names_the_station_it_sends_work_back_to_and_the_cap(self):
        out = run_entry("lines", "web", data=sample_data()).stdout
        self.assertIn("sends it back to Build, 2 times at most.", out)

    def test_line_added_requirements_are_listed_under_their_station(self):
        out = run_entry("lines", "web", data=sample_data()).stdout
        self.assertIn("This Line also asks:", out)
        self.assertIn("- The report names what was looked at", out)

    def test_default_line_review_sends_back_to_implement(self):
        out = run_entry("lines", "default", data=sample_data()).stdout
        self.assertIn("sends it back to Implement, 2 times at most.", out)

    def test_a_node_without_a_station_uses_its_brief(self):
        nodes = [{"id": "draft", "kind": "agent", "role": "writer", "brief": "Writes the first draft."}]
        obj = {"name": "plain", "purpose": "Writes a draft.", "nodes": nodes}
        data = {"versions": VERSIONS, "lines": [
            {"name": None, "projects": [], "files": []},
            {"name": "plain", "projects": [], "files": files_for(obj)},
        ]}
        out = run_entry("lines", "plain", data=data).stdout
        self.assertIn("1. Draft", out)
        self.assertIn("Writes the first draft.", out)


class MissingOrRefused(unittest.TestCase):
    def test_line_without_files_is_not_installed_and_exits_zero(self):
        data = {"versions": VERSIONS, "lines": [
            {"name": None, "projects": [], "files": []},
            {"name": "draft", "projects": [], "files": []},
        ]}
        listing = run_entry("lines", data=data)
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn("This Line is not installed.", listing.stdout)
        detail = run_entry("lines", "draft", data=data)
        self.assertEqual(detail.returncode, 0, detail.stderr)
        self.assertIn("draft, for no project", detail.stdout)
        self.assertIn("This Line is not installed.", detail.stdout)

    def test_refused_package_shows_the_loader_reason_and_exits_zero(self):
        bad = {"name": "bad", "purpose": "x", "nodes": [
            {"id": "a", "kind": "agent", "station": "no-such-station"}]}
        data = {"versions": VERSIONS, "lines": [
            {"name": None, "projects": [], "files": []},
            {"name": "bad", "projects": ["p"], "files": files_for(bad)},
        ]}
        r = run_entry("lines", "bad", data=data)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("bad, for p", r.stdout)
        self.assertIn("no-such-station", r.stdout)
        listing = run_entry("lines", data=data)
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn("no-such-station", listing.stdout)

    def test_unknown_name_exits_two_and_lists_the_lines(self):
        r = run_entry("lines", "nope", data=sample_data())
        self.assertEqual(r.returncode, 2)
        self.assertIn("No Line is called \"nope\"", r.stdout)
        self.assertIn("default", r.stdout)
        self.assertIn("web", r.stdout)

    def test_missing_lines_key_shows_default_and_says_others_are_unknown(self):
        for data in ({"versions": VERSIONS}, {"versions": VERSIONS, "lines": None}):
            with self.subTest(data=data):
                r = run_entry("lines", data=data)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("The Kernel could not say which other Lines there are.", r.stdout)
                self.assertIn("default, for SIA itself", r.stdout)
                self.assertIn("Implement → Review → Check → Deliver", r.stdout)

    def test_bad_lines_shapes_do_not_crash(self):
        for bad in ("坏", 7, {}, [None, 1, "x", [], {"projects": []}]):
            with self.subTest(bad=bad):
                r = run_entry("lines", data={"versions": VERSIONS, "lines": bad})
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stderr, "")
                self.assertNotIn("Traceback", r.stdout + r.stderr)
                self.assertNotIn("None", r.stdout)
                self.assertTrue(r.stdout.strip())


if __name__ == "__main__":
    unittest.main()
