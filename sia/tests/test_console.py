"""Checks of sia console (sia/console.py).

The command is run the way the Kernel runs it: a separate Python process that reads JSON on standard input and
writes into data["output_dir"]. The checks look at what a person gets: the exit code, what is said on standard
output, and the page file itself.
The page draws what the command decided, and decides nothing itself, so reading the page's data is reading what a
person sees drawn: which line a Run is on, which station its workpiece sits at, whether it is on a shelf or in a
bin, and where each line's digital worker stands. The labels the page floats over the floor are placed by the
page's own script, which the checks here run with a made-up DOM (see LabelsOnTheFloor). What else the page does
in a browser (the camera, the walk in, the zoom) no check here runs; the page is rendered and looked at outside
the sandbox.
"""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from sia.tests.test_commands import run_entry

MAX_BYTES = 1_000_000    # the Kernel takes an output file of at most 1 MB (ADR-0015)

SEATS = [{"name": "seat-1", "implementer": "mcode", "reviewer": "codex"},
         {"name": "seat-2", "implementer": "mcode", "reviewer": "codex"},
         {"name": "seat-3", "implementer": "mcode", "reviewer": "codex"}]
STATIONS = ["领料", "加工", "检验", "质检", "自检", "出厂", "交付"]


def run(number, status, station="", role="", slot="", started="2026-12-15T10:00:00+08:00", ended=""):
    """One Run as the Kernel writes it."""
    return {"number": number, "id": f"a-{number:04d}", "item": str(number), "title": f"第 {number} 项", "status": status,
            "station": station, "role": role, "slot": slot,
            "programs": {"implementer": "mcode", "reviewer": "codex"},
            "started_at": started, "ended_at": ended, "ref": ""}


def state(runs, capacity=2, questions=()):
    return {
        "versions": [{"version": 1, "installed_at": "2026-12-09T14:04:07+08:00", "summary": "seed version",
                      "cost_usd": "0", "current": True}],
        "progress": {
            "runs": list(runs),
            "questions": list(questions),
            "lines": [{"name": "default", "capacity": capacity, "slots": SEATS[:capacity]}],
            "quota": [{"program": "mcode", "seconds": 2648,
                       "tokens": {"input": 1234, "cache_read": 56789, "cache_write": 12, "output": 3456,
                                  "reasoning": 78}}],
        },
    }


# Two lines at work: one Run being built, one being reviewed and waiting for an answer; and finished work of
# every kind.
STATE = state(
    [
        run(1, "running", station="work", role="implementer", slot="seat-1", started="2026-12-15T10:00:00+08:00"),
        run(2, "running", station="work", role="reviewer", slot="seat-2", started="2026-12-15T10:05:00+08:00"),
        run(3, "succeeded", station="wrap-up", slot="seat-1", started="2026-12-14T22:10:00+08:00",
            ended="2026-12-14T23:40:00+08:00"),
        run(4, "failed", station="candidate checks", slot="seat-2", started="2026-12-14T18:00:00+08:00",
            ended="2026-12-14T20:00:00+08:00"),
        run(5, "abandoned", slot="seat-1", started="2026-12-15T08:00:00+08:00",
            ended="2026-12-15T09:00:00+08:00"),
    ],
    questions=[{"number": 2, "run": 2, "kind": "clarify", "text": "按哪个清单修？",
                "asked_at": "2026-12-15T10:20:00+08:00"}],
)

# One Run at each of the seven stations, all on one line.
SEVEN = state(
    [
        run(1, "running", slot="0", started="2026-12-15T10:00:00+08:00"),
        run(2, "running", station="work", role="implementer", slot="0", started="2026-12-15T10:01:00+08:00"),
        run(3, "running", station="work", role="reviewer", slot="0", started="2026-12-15T10:02:00+08:00"),
        run(4, "running", station="candidate checks", role="implementer", slot="0",
            started="2026-12-15T10:03:00+08:00"),
        run(5, "running", station="self-change check", slot="0", started="2026-12-15T10:04:00+08:00"),
        run(6, "running", station="queued for the swap", slot="0", started="2026-12-15T10:05:00+08:00"),
        run(7, "running", station="wrap-up", slot="0", started="2026-12-15T10:06:00+08:00"),
    ],
    capacity=1,
)

# What the factory building is made of, and the views the bottom bar switches between.
PARTS = [("tower", "服务塔"), ("stair", "楼梯"), ("elevator", "电梯"), ("pipe", "管道"),
         ("line", "产线"), ("worker", "数字员工"), ("piece", "工件")]
VIEWS = [("facade", "外立面"), ("hall", "车间"), ("line", "产线"), ("station", "工位")]

# The raw words the Kernel writes into a Run; the page shows a Chinese word for each of them.
STATUSES = ["running", "stopped", "limit_reached", "waiting", "succeeded", "failed", "abandoned"]
RAW_STATIONS = ["work", "candidate checks", "self-change check", "queued for the swap", "wrap-up"]
ROLES = ["implementer", "reviewer"]


class PageCase(unittest.TestCase):
    """Runs the command the way the Kernel runs it and reads what it wrote."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output_dir = folder.name

    def page(self, data):
        """Run the command and return (what it said, the page it wrote)."""
        for old in Path(self.output_dir).iterdir():     # each call starts from an empty folder
            old.unlink()
        r = run_entry("console", data=dict(data, output_dir=self.output_dir))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stderr, "")
        written = sorted(Path(self.output_dir).iterdir())
        self.assertEqual(len(written), 1, f"the command wrote {written}")
        return r.stdout, written[0].read_text(encoding="utf-8")

    def payload(self, data):
        """The data the page draws, read out of the page it wrote."""
        _, page = self.page(data)
        found = re.search(r'<script id="sia-data" type="application/json">(.*?)</script>', page, re.S)
        self.assertIsNotNone(found, "the page carries no data")
        return json.loads(found.group(1))

    def by_number(self, payload):
        return {item["number"]: item for item in payload["runs"]}


class Page(PageCase):
    """What the page carries: the Runs, the lines, the workers, and the words the panel says."""

    def test_writes_one_complete_page_into_output_dir_and_says_where(self):
        said, page = self.page(STATE)
        name = sorted(Path(self.output_dir).iterdir())[0].name
        self.assertTrue(name in said, f"the command did not name the file it wrote: {said}")
        self.assertTrue(page.startswith("<!DOCTYPE html>"), "the page does not start as an HTML document")
        self.assertTrue(page.rstrip().endswith("</html>"), "the page does not end as an HTML document")
        self.assertTrue("<canvas" in page, "the page has no canvas to draw on")

    def test_page_shows_the_seven_stations_a_shelf_and_a_bin(self):
        _, page = self.page(STATE)
        payload = self.payload(STATE)
        self.assertEqual(payload["stations"], STATIONS, "the page does not carry the seven stations in order")
        for word in STATIONS + ["成品架", "废品箱", "退回返工"]:
            self.assertTrue(word in page, f"the page does not show {word}")

    def test_every_line_has_one_digital_worker(self):
        payload = self.payload(STATE)
        self.assertEqual(len(payload["lines"]), 2, "two seats do not give two lines")
        for line in payload["lines"]:
            self.assertIn(line["worker"]["state"], ("working", "waiting", "idle"))
            self.assertIn(line["worker"]["station"], range(7))

    def test_an_open_run_sits_at_the_station_its_work_names(self):
        payload = self.payload(SEVEN)
        sits = {item["number"]: item["station_index"] for item in payload["runs"]}
        self.assertEqual(sits, {1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 7: 6},
                         "a Run does not sit at the station its work names")
        for item in payload["runs"]:
            self.assertEqual(item["place"], "station", "an open Run is not on a belt")

    def test_a_run_at_a_station_of_the_kernel_is_kept_there_when_it_waits(self):
        waiting = state([run(1, "waiting", station="candidate checks", slot="seat-1")], capacity=1)
        payload = self.payload(waiting)
        item = payload["runs"][0]
        self.assertEqual((item["place"], item["station_index"], item["waiting"]), ("station", 3, True))
        worker = payload["lines"][0]["worker"]
        self.assertEqual((worker["station"], worker["side"], worker["name"], worker["state"]),
                         (3, "kernel", "内核", "waiting"))

    def test_a_finished_run_leaves_the_belt_for_the_shelf_or_the_bin(self):
        payload = self.payload(STATE)
        items = self.by_number(payload)
        self.assertEqual((items[3]["place"], items[3]["station_index"], items[3]["tone"]), ("shelf", None, "succeeded"))
        self.assertEqual((items[4]["place"], items[4]["station_index"], items[4]["tone"]), ("bin", None, "failed"))
        self.assertEqual((items[5]["place"], items[5]["station_index"], items[5]["tone"]), ("shelf", None, "stopped"))
        self.assertEqual((items[1]["place"], items[1]["tone"]), ("station", "running"))

    def test_the_shelf_reads_left_to_right_by_end_time_with_the_stopped_ones_last(self):
        done = state(
            [
                run(1, "succeeded", slot="seat-1", ended="2026-12-14T10:00:00+08:00"),
                run(2, "succeeded", slot="seat-1", ended="2026-12-14T09:00:00+08:00"),
                run(3, "abandoned", slot="seat-1", ended="2026-12-14T08:00:00+08:00"),
                run(4, "succeeded", slot="seat-1", ended="2026-12-14T11:00:00+08:00"),
            ],
            capacity=1,
        )
        payload = self.payload(done)
        order = sorted((item for item in payload["runs"] if item["place"] == "shelf"),
                       key=lambda item: item["order"])
        self.assertEqual([item["number"] for item in order], [2, 1, 4, 3],
                         "the shelf is not in end-time order with the stopped ones at the right end")
        self.assertTrue(all(item["shown"] for item in order))

    def test_a_shelf_keeps_the_most_recent_work_and_says_what_it_left_out(self):
        many = state([run(number, "succeeded", slot="seat-1", ended=f"2026-12-14T10:{number:02d}:00+08:00")
                      for number in range(1, 26)], capacity=1)
        payload = self.payload(many)
        shelf = [item for item in payload["runs"] if item["place"] == "shelf"]
        drawn = sorted((item for item in shelf if item["shown"]), key=lambda item: item["order"])
        self.assertEqual([item["number"] for item in drawn], list(range(6, 26)),
                         "the shelf does not keep the twenty most recent Runs in end-time order")
        self.assertEqual(payload["lines"][0]["shelf_left_out"], 5)

    def test_failed_work_stays_inside_the_bin_however_full_the_shelf_is(self):
        """The bin numbers its own work from zero, so a full shelf beside it cannot lift a failed piece out."""
        for shelf in (6, 20):
            with self.subTest(shelf=shelf):
                runs = [run(number, "succeeded", slot="seat-1", ended=f"2026-12-14T10:{number:02d}:00+08:00")
                        for number in range(1, shelf + 1)]
                runs.append(run(99, "failed", slot="seat-1", ended="2026-12-14T11:00:00+08:00"))
                payload = self.payload(state(runs, capacity=1))
                on_shelf = sorted((item for item in payload["runs"] if item["place"] == "shelf"),
                                  key=lambda item: item["order"])
                in_bin = [item for item in payload["runs"] if item["place"] == "bin"]
                self.assertEqual([item["order"] for item in on_shelf], list(range(len(on_shelf))),
                                 "the shelf does not number its own work from zero")
                self.assertEqual([item["order"] for item in in_bin], [0],
                                 "the failed piece does not sit first in its bin")

    def test_a_bin_keeps_the_most_recent_failures_and_says_what_it_left_out(self):
        runs = [run(number, "failed", slot="seat-1", ended=f"2026-12-14T10:{number:02d}:00+08:00")
                for number in range(1, 13)]
        payload = self.payload(state(runs, capacity=1))
        in_bin = sorted((item for item in payload["runs"] if item["place"] == "bin" and item["shown"]),
                        key=lambda item: item["order"])
        self.assertEqual([item["number"] for item in in_bin], list(range(5, 13)),
                         "the bin does not keep the most recent failures in end-time order")
        self.assertEqual([item["order"] for item in in_bin], list(range(8)))
        self.assertEqual(payload["lines"][0]["bin_left_out"], 4)

    def test_each_line_names_the_program_of_its_own_seat(self):
        data = state([run(1, "running", station="work", role="implementer", slot="seat-1"),
                      run(2, "running", station="work", role="implementer", slot="seat-2")], capacity=2)
        data["progress"]["lines"][0]["slots"] = [
            {"name": "seat-1", "implementer": "mcode", "reviewer": "codex"},
            {"name": "seat-2", "implementer": "claude-code", "reviewer": "opencode"},
        ]
        payload = self.payload(data)
        self.assertEqual([line["worker"]["name"] for line in payload["lines"]], ["mcode", "claude-code"],
                         "a line does not name the program of its own seat")

    def test_a_run_goes_to_the_line_its_slot_names(self):
        payload = self.payload(STATE)
        items = self.by_number(payload)
        self.assertEqual([items[1]["line"], items[3]["line"], items[5]["line"]], [0, 0, 0])
        self.assertEqual([items[2]["line"], items[4]["line"]], [1, 1])

    def test_each_worker_stands_at_the_station_of_its_run_with_its_own_colour_and_name(self):
        payload = self.payload(STATE)
        items = self.by_number(payload)
        builder = payload["lines"][0]["worker"]
        self.assertEqual((builder["station"], builder["side"], builder["name"], builder["state"]),
                         (items[1]["station_index"], "implementer", "mcode", "working"))
        self.assertEqual(payload["sides"][builder["side"]]["color"], "#10b981")
        checker = payload["lines"][1]["worker"]
        self.assertEqual((checker["station"], checker["side"], checker["name"], checker["state"]),
                         (items[2]["station_index"], "reviewer", "codex", "waiting"))
        self.assertEqual(payload["sides"][checker["side"]]["color"], "#4f46e5")

    def test_a_line_with_no_run_keeps_its_worker_at_the_start(self):
        idle = state([run(1, "running", station="work", role="implementer", slot="seat-1")], capacity=2)
        worker = self.payload(idle)["lines"][1]["worker"]
        self.assertEqual((worker["station"], worker["side"], worker["name"], worker["state"]), (0, "kernel", "内核", "idle"))

    def test_the_worker_of_a_line_follows_the_run_that_started_last(self):
        payload = self.payload(SEVEN)
        worker = payload["lines"][0]["worker"]
        self.assertEqual((worker["station"], worker["side"], worker["name"], worker["state"]), (6, "kernel", "内核", "working"))

    def test_capacity_of_one_two_and_three_draws_one_two_and_three_lines(self):
        for capacity in (1, 2, 3):
            with self.subTest(capacity=capacity):
                data = state(
                    [run(number, "running", station="work", role="implementer", slot=f"seat-{number}")
                     for number in range(1, capacity + 1)],
                    capacity=capacity,
                )
                payload = self.payload(data)
                self.assertEqual(len(payload["lines"]), capacity, f"capacity {capacity} does not draw that many lines")
                self.assertEqual([line["worker"]["station"] for line in payload["lines"]], [1] * capacity)
                self.assertEqual([item["line"] for item in payload["runs"]], list(range(capacity)))

    def test_page_carries_the_state_it_was_given(self):
        _, page = self.page(STATE)
        for text in ("第 1 项", "第 3 项", "按哪个清单修？", "candidate checks", "实现方 mcode · 把关方 codex"):
            self.assertTrue(text in page, f"the page does not carry {text!r}")

    def test_page_points_nowhere_and_stays_within_one_megabyte(self):
        data = dict(STATE)
        data["progress"] = dict(STATE["progress"])
        data["progress"]["runs"] = [dict(STATE["progress"]["runs"][0], title="看 https://example.com/notes 里的说明",
                                         ref="https://example.com/ref")]
        _, page = self.page(data)
        self.assertFalse("https://" in page, "the page points at a link")
        self.assertLessEqual(len(page.encode("utf-8")), MAX_BYTES)

    def test_page_says_in_chinese_what_each_raw_status_station_and_role_means(self):
        """The panel is written in Chinese: every raw word of a Run has a Chinese word in the page."""
        _, page = self.page(STATE)
        untranslated = []
        for word in STATUSES + RAW_STATIONS + ROLES:
            key = re.escape(word.lower().replace("_", " ").replace("-", " "))
            if not re.search(key + r'"?\s*:\s*"[^"]*[\u4e00-\u9fff][^"]*"', page):
                untranslated.append(word)
        self.assertEqual(untranslated, [], "these raw words have no Chinese word in the page")

    def test_the_panel_names_the_side_of_each_program(self):
        """A program list that names its sides in plain words still reads 实现方 … · 把关方 … in the panel."""
        data = state([run(1, "running", station="work", role="implementer", slot="seat-1")], capacity=1)
        for programs in (["implementer", "mcode", "reviewer", "mcode"], ["implementer: mcode", "reviewer mcode"]):
            with self.subTest(programs=programs):
                data["progress"]["runs"][0]["programs"] = programs
                text = self.payload(data)["runs"][0]["programs_text"]
                self.assertEqual(text, "实现方 mcode · 把关方 mcode", "the panel does not name the side of each program")
                self.assertNotIn("implementer", text, "the panel prints a raw side name")

    def test_state_that_cannot_fit_in_one_page_is_refused_plainly(self):
        big = dict(STATE)
        big["progress"] = dict(STATE["progress"])
        big["progress"]["questions"] = [{"number": i, "run": 1, "kind": "clarify", "text": "问" * 400,
                                         "asked_at": "2026-12-15T10:20:00+08:00"} for i in range(4000)]
        r = run_entry("console", data=dict(big, output_dir=self.output_dir))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertTrue("over 1 MB" in r.stdout, f"the refusal is not plain: {r.stdout}")
        self.assertEqual(list(Path(self.output_dir).iterdir()), [], "a page was written all the same")


class Factory(Page):
    """The page draws a factory building, not belts on open ground: its parts, its views and its bottom bar."""

    def dock(self):
        _, page = self.page(STATE)
        found = re.search(r'<footer id="dock".*?</footer>', page, re.S)
        self.assertIsNotNone(found, "the page has no bottom bar")
        return page, found.group(0)

    def test_the_page_marks_the_factory_and_every_kind_of_part_it_is_built_from(self):
        _, page = self.page(STATE)
        self.assertIn("厂房", page, "the page does not speak of a factory building")
        for key, word in PARTS:
            self.assertIn(f'data-part="{key}"', page, f"the page has no button for the {word}")
            self.assertIn(word, page, f"the page does not name the {word}")

    def test_the_bottom_bar_holds_the_four_views_and_the_part_buttons(self):
        _, dock = self.dock()
        for key, word in VIEWS:
            self.assertIn(f'data-view="{key}"', dock, f"the bottom bar has no {word} view")
            self.assertIn(word, dock, f"the bottom bar does not name the {word} view")
        for key, word in PARTS + [("all", "整座厂房")]:
            self.assertIn(f'data-part="{key}"', dock, f"the bottom bar has no {word} button")
            self.assertIn(word, dock, f"the bottom bar does not name the {word}")

    def test_the_four_views_are_the_only_views_in_the_bottom_bar(self):
        _, dock = self.dock()
        self.assertEqual(sorted(re.findall(r'data-view="([^"]+)"', dock)), sorted(key for key, _ in VIEWS))

    def test_a_narrow_screen_keeps_the_scene_at_least_300px_tall(self):
        _, page = self.page(STATE)
        found = re.search(r"@media \(max-width: 860px\) \{(.*?)\n\}", page, re.S)
        self.assertIsNotNone(found, "the page has no rules for a narrow screen")
        block = found.group(1)
        runs = re.search(r"#runs \{(.*?)\}", block, re.S)
        side = re.search(r"#side \{(.*?)\}", block, re.S)
        self.assertIsNotNone(runs, "a narrow screen does not lay out the Runs panel")
        self.assertIsNotNone(side, "a narrow screen does not lay out the side panel")
        self.assertIn("18vh", runs.group(1), "the Runs panel takes more than 18% of a narrow screen")
        self.assertIn("26vh", side.group(1), "the side panel takes more than 26% of a narrow screen")
        self.assertIn("300px", runs.group(1) + side.group(1), "nothing keeps 300px of a narrow screen for the scene")

    def test_the_page_is_one_self_contained_file(self):
        _, page = self.page(STATE)
        for mark in ("https://", "http://", "<script src", "<link ", "@import", "url(", "<iframe", "<img "):
            self.assertNotIn(mark, page, f"the page reaches outside itself: {mark}")


class Labels(PageCase):
    """What floats over the floor: one task label, one count plate over each rack that holds something, and
    nothing moved to make room."""

    def test_one_task_label_is_drawn_at_a_time(self):
        _, page = self.page(STATE)
        self.assertEqual(page.count('id="task"'), 1, "the page does not carry exactly one task label")
        self.assertEqual(page.count('id="task-line"'), 1, "the page does not carry exactly one line under it")
        self.assertNotIn("plate num", page, "the page still draws a number plate for every Run")

    def test_the_page_starts_on_the_run_that_is_at_work(self):
        payload = self.payload(STATE)
        started = payload["runs"][payload["focus"]]
        self.assertEqual((started["number"], started["place"]), (2, "station"),
                         "the page does not start on the Run at work that started last")

    def test_without_a_run_at_work_the_page_starts_on_the_latest_one(self):
        done = state([run(1, "succeeded", slot="seat-1", started="2026-12-14T10:00:00+08:00",
                          ended="2026-12-14T11:00:00+08:00"),
                      run(2, "succeeded", slot="seat-1", started="2026-12-14T12:00:00+08:00",
                          ended="2026-12-14T13:00:00+08:00")], capacity=1)
        payload = self.payload(done)
        self.assertEqual(payload["runs"][payload["focus"]]["number"], 2,
                         "with no Run at work the page does not start on the latest one")

    def test_a_shelf_and_a_bin_each_carry_one_count_plate(self):
        payload = self.payload(STATE)
        lines = payload["lines"]
        self.assertEqual([line["shelf_plate"] for line in lines], ["成品 2 件", "成品 0 件"])
        self.assertEqual([line["bin_plate"] for line in lines], ["废品 0 件", "废品 1 件"])
        _, page = self.page(STATE)
        self.assertEqual(page.count("line.shelf_plate"), 1, "the page does not draw one plate for a shelf")
        self.assertEqual(page.count("line.bin_plate"), 1, "the page does not draw one plate for a bin")

    def test_a_count_plate_counts_every_piece_of_its_rack(self):
        many = state([run(number, "succeeded", slot="seat-1", ended=f"2026-12-14T10:{number:02d}:00+08:00")
                      for number in range(1, 26)], capacity=1)
        line = self.payload(many)["lines"][0]
        self.assertEqual((line["shelf_count"], line["shelf_plate"], line["shelf_left_out"]), (25, "成品 25 件", 5),
                         "the plate over the shelf does not count every finished piece of its line")

    def test_no_label_is_moved_to_make_room_for_another(self):
        _, page = self.page(STATE)
        for mark in ("stackUp", "overlaps", "LABEL_GAP"):
            self.assertNotIn(mark, page, f"the page still moves labels apart: {mark}")


# ---------- the labels as the page places them ----------

NODE = shutil.which("node")
HARNESS = Path(__file__).with_name("labels_harness.js")

# A floor measured in screen pixels: the stations 90 apart, the shelf and the bin well to the right, one line 400
# below the other. Nothing touches anything here unless a check puts it there. The words on the labels are made
# up, so that a check can tell one label from another.
FLOOR = {"lineDz": 400, "stationDx": 90, "signY": 100, "signZ": 0, "padTop": 0, "padZ": 0,
         "shelfX0": 700, "shelfLen": 60, "shelfTop": 0, "shelfZ": 0, "binX": 900, "binH": 0, "binZ": 0,
         "robot": 1, "box": 1}
FREE = {"x0": -1000, "x1": 3000, "y0": -1000, "y1": 3000}
STATION_NAMES = ["one", "two", "three", "four", "five", "six", "seven"]
# Two lines: the first has two finished pieces on its shelf and an empty bin, the second an empty shelf and one
# piece in its bin. One Run at work at the second station of the first line, whose worker is at work.
FLOOR_LINES = [{"shelf_count": 2, "bin_count": 0, "shelf_plate": "shelf 2", "bin_plate": "bin 0"},
               {"shelf_count": 0, "bin_count": 1, "shelf_plate": "shelf 0", "bin_plate": "bin 1"}]
FLOOR_RUNS = [{"place": "station", "line": 0, "station_index": 1, "shown": True, "number": 1,
               "title": "task one", "kind": "running", "box": [300, 300, 0]}]
FLOOR_WORKERS = [{"line": 0, "state": "working", "x": 400, "y": 0, "z": 0, "name": "worker one"},
                 {"line": 1, "state": "idle", "x": 400, "y": 0, "z": 400, "name": "worker two"}]


def view(name="hall", only=None, narrow=False):
    return {"view": name, "only": only, "narrow": narrow, "hover": -1, "focus": 0}


def run_labels(page, scenario):
    """Run the labels of a page against a made-up DOM and floor, and say what they created and drew."""
    if not NODE:
        # These are the only checks that run the page's own script, so they fail rather than pass unchecked:
        # a machine without node has not checked the labels of the page at all.
        raise AssertionError("these checks run the page's labels with node, and this machine has no node, so the "
                             "labels of the page are not checked here")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "page.html"
        path.write_text(page, encoding="utf-8")
        r = subprocess.run([NODE, str(HARNESS), str(path)], input=json.dumps(scenario, ensure_ascii=False),
                           capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise AssertionError(f"the labels could not be run: {r.stderr}")
    answer = json.loads(r.stdout)
    if "error" in answer:
        raise AssertionError(answer["error"])
    return answer


def touching(a, b):
    """Two labels touch as soon as their rectangles on the screen have any part in common."""
    return a["x0"] <= b["x1"] and b["x0"] <= a["x1"] and a["y0"] <= b["y1"] and b["y0"] <= a["y1"]


class LabelsOnTheFloor(PageCase):
    """The labels the page places over the floor, run with a made-up DOM: what is created, and what is drawn."""

    def place(self, views, floor=None, runs=None, workers=None):
        _, page = self.page(STATE)
        scenario = {"stations": STATION_NAMES, "lines": FLOOR_LINES, "runs": runs or FLOOR_RUNS,
                    "workers": workers or FLOOR_WORKERS, "line": 0, "free": FREE,
                    "floor": dict(FLOOR, **(floor or {})), "views": views}
        answer = run_labels(page, scenario)
        for placement in answer["placements"]:
            drawn = placement["drawn"]
            for index, first in enumerate(drawn):
                for second in drawn[index + 1:]:
                    self.assertFalse(touching(first["rect"], second["rect"]),
                                     f"two labels are drawn on top of each other: {first['text']} and "
                                     f"{second['text']} in {placement['view']}")
        return answer

    def kinds(self, placement):
        return [item["kind"] for item in placement["drawn"]]

    def words(self, placement, kind):
        return [item["text"] for item in placement["drawn"] if item["kind"] == kind]

    def lines(self, placement, kind):
        return [item["line"] for item in placement["drawn"] if item["kind"] == kind]

    def test_a_rack_with_nothing_on_it_carries_no_count_plate(self):
        created = [item["text"] for item in self.place([view()])["created"]]
        self.assertIn("shelf 2", created, "the shelf with two pieces on it has no count plate")
        self.assertIn("bin 1", created, "the bin with one piece in it has no count plate")
        for word in ("shelf 0", "bin 0"):
            self.assertNotIn(word, created, f"a rack with nothing on it still carries a plate: {word}")

    def test_the_edge_of_the_shelf_carries_no_time_mark(self):
        created = [item["cls"] for item in self.place([view()])["created"]]
        self.assertFalse([cls for cls in created if "tick" in cls], "the page still creates a time mark")

    def test_the_facade_view_keeps_the_task_label_the_workers_at_work_and_the_running_stations(self):
        placement = self.place([view("facade")])["placements"][0]
        self.assertEqual(sorted(set(self.kinds(placement))), ["sign", "task", "worker"],
                         "the facade view draws more than the task label, the workers at work and the "
                         "stations that are running")
        self.assertEqual(self.words(placement, "sign"), ["two"],
                         "the facade view draws a station that is not running")
        self.assertEqual(self.words(placement, "worker"), ["worker one"],
                         "the facade view draws a worker that is idle")

    def test_the_rework_board_is_drawn_as_a_station_board(self):
        answer = self.place([view("hall"), view("line"), view("station"), view("facade"),
                             view("hall", only="line"), view("hall", only="line", narrow=True)])
        hall, line, station, facade, alone, alone_narrow = answer["placements"]
        for placement in (hall, line, station):
            self.assertEqual(self.lines(placement, "rework"), [0],
                             f"the {placement['view']['view']} view does not draw the board of the line it looks at")
        self.assertEqual(self.lines(facade, "rework"), [], "the facade view draws a rework board")
        self.assertEqual(sorted(self.lines(alone, "rework")), [0, 1],
                         "a line looked at on its own on a wide screen does not draw every rework board")
        self.assertEqual(self.lines(alone_narrow, "rework"), [0],
                         "a line looked at on its own on a narrow screen draws more than the line it looks at")

    def test_a_line_looked_at_alone_on_a_narrow_screen_shows_the_line_it_looks_at(self):
        answer = self.place([view("hall", only="line"), view("hall", only="line", narrow=True)])
        wide, narrow = answer["placements"]
        self.assertEqual(sorted({item["line"] for item in wide["drawn"] if item["kind"] in ("sign", "rework")}),
                         [0, 1], "a line looked at on its own on a wide screen leaves a line's boards out")
        self.assertEqual({item["line"] for item in narrow["drawn"] if item["kind"] in ("sign", "rework")}, {0},
                         "a line looked at on its own on a narrow screen draws the boards of another line")

    def test_a_label_that_would_touch_a_drawn_one_is_left_out_and_none_is_moved(self):
        # The shelf of the first line is moved over its second station, so its count plate sits on the rework
        # board; and the workpiece under the task label is moved under the second station's board.
        answer = self.place([view()], floor={"shelfX0": 90},
                            runs=[dict(FLOOR_RUNS[0], box=[90, 98.97, 0])])
        placement = answer["placements"][0]
        self.assertEqual(self.words(placement, "task"), ["task one"], "the task label is not drawn")
        self.assertEqual(self.lines(placement, "rework"), [0], "the board drawn first is left out")
        self.assertNotIn("shelf 2", self.words(placement, "count"),
                         "a count plate is drawn on top of a board that was drawn before it")
        self.assertNotIn("two", self.words(placement, "sign"),
                         "a station board is drawn on top of the task label")
        left_out = [item for item in placement["nodes"] if not item["shown"]]
        self.assertTrue(left_out, "nothing was left out, so nothing proves that a label is left out")
        for item in left_out:
            self.assertEqual(item["transform"], "", f"a label that is left out was moved: {item['text']}")

    def test_the_plate_of_a_worker_waiting_for_an_answer_does_not_push_out_a_running_station(self):
        # The plate of the waiting worker is put on top of the board of the station that is running.
        waiting = dict(FLOOR_WORKERS[1], state="waiting", x=90, y=0, z=100)
        placement = self.place([view()], workers=[FLOOR_WORKERS[0], waiting])["placements"][0]
        self.assertIn("two", self.words(placement, "sign"),
                      "the board of the station that is running is left out for a waiting worker's plate")
        self.assertEqual(self.words(placement, "worker"), ["worker one"],
                         "the plate of a worker waiting for an answer is drawn over the board of a running station")

    def test_the_task_label_is_drawn_whatever_stands_where_it_goes(self):
        # The task label is put on top of the second station's board, which the order of the page draws after it.
        answer = self.place([view()], runs=[dict(FLOOR_RUNS[0], box=[90, 98.97, 0])])
        placement = answer["placements"][0]
        self.assertEqual(self.words(placement, "task"), ["task one"], "the task label is not drawn")
        self.assertNotIn("two", self.words(placement, "sign"), "a station board is drawn over the task label")


class BrokenState(unittest.TestCase):
    """Data that is not in the shape the page reads must not crash the command, and must be said plainly."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output_dir = folder.name

    def run_console(self, data):
        r = run_entry("console", data=dict(data, output_dir=self.output_dir))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stderr, "")
        written = sorted(Path(self.output_dir).iterdir())
        self.assertEqual(len(written), 1, f"the command wrote {written}")
        page = written[0].read_text(encoding="utf-8")
        self.assertTrue(page.rstrip().endswith("</html>"), "the page is cut off")
        return r.stdout

    def test_empty_data_gives_an_empty_page_and_says_so(self):
        said = self.run_console({})
        self.assertTrue("no progress data" in said, said)

    def test_runs_missing_is_explained(self):
        said = self.run_console({"progress": {"questions": []}})
        self.assertTrue("progress has no runs" in said, said)

    def test_runs_that_is_not_a_list_is_explained(self):
        said = self.run_console({"progress": {"runs": {"number": 4}, "questions": []}})
        self.assertTrue("progress.runs is not a list" in said, said)

    def test_questions_that_is_not_a_list_is_explained(self):
        said = self.run_console({"progress": {"runs": [], "questions": "none"}})
        self.assertTrue("progress.questions is not a list" in said, said)

    def test_no_runs_at_all_is_explained(self):
        said = self.run_console({"progress": {"runs": [], "questions": []}})
        self.assertTrue("no Runs yet" in said, said)

    def test_the_note_says_how_many_empty_lines_the_page_shows(self):
        said = self.run_console({"progress": {"runs": [], "questions": [], "lines": [{"capacity": 8}]}})
        self.assertIn("8 empty lines", said, said)

    def test_lines_without_seats_give_one_line_and_say_so(self):
        said = self.run_console({"progress": {"runs": [], "questions": [], "lines": [{"name": "default"}]}})
        self.assertTrue("no parallel seats" in said, said)

    def test_more_seats_than_the_page_draws_are_said_plainly(self):
        said = self.run_console({"progress": {"runs": [], "questions": [],
                                              "lines": [{"name": "default", "capacity": 12}]}})
        self.assertTrue("12 parallel seats" in said, said)

    def test_data_that_is_not_an_object_is_explained(self):
        r = run_entry("console", data=["not", "an", "object"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue("no output_dir" in r.stdout, r.stdout)


if __name__ == "__main__":
    unittest.main()
