"""Seats given to Agencies (ADR-0027 step 1b): a project has its own seats, the dispatcher picks the seat, one seat holds one Run at a time.

Fake agents and fake GitHub only. A project's Orders are still filed in SIA's repository and point at it with a
project:<name> label. Without agency, things are as before, guarded by tests/test_replay.py.
"""

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import agents, keeper, limits, processes, project_flow, seats, start
from kernel.limits import ConfigError
from tests import test_picking, test_projects
from tests.test_orchestration import REPO
from tests.test_processes import BEFORE, BEFORE_IN_WORDS, in_words
from tests.test_parallel import impl_writes

FAKE = {"implementer": "fake", "reviewer": "fake"}
CODEX = {"implementer": "fake-codex", "reviewer": "fake-codex"}
FRONT = {**FAKE, "agency": "front"}

# Runs `sia serve` in its own process, so the test can kill the dispatcher, or slow the supervisor, at the moment that matters.
DISPATCHER = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
from kernel import parallel, seats
from kernel.supervisor import Kernel
how, delay, seats.TAKEOVER_SECONDS = sys.argv[3], float(sys.argv[4]), float(sys.argv[5])
real = parallel._spawn
def spawn(k, attempt_id, action, token=None):
    if action != how.split("-")[0]:
        return real(k, attempt_id, action, token)
    if how.endswith("-before"):
        os._exit(9)                       # the seat is written, the supervisor not started yet
    slow = f"time.sleep({delay})"         # the supervisor started and has not taken over yet
    begun = k.kernel_dir / "begun"
    if how.endswith("-begun"):            # it has, and has not come to the Run's first step yet
        slow = ("from pathlib import Path; from kernel import landing; drive = landing.drive; "
                f"landing.drive = lambda *a: Path({str(begun)!r}).touch() or time.sleep({delay}) or drive(*a)")
    parallel.WORKER_BOOT = (f"import sys, time; sys.path.insert(0, sys.argv[1]); {slow}; "
                            f"from kernel import seats; seats.TAKEOVER_SECONDS = {seats.TAKEOVER_SECONDS}; "
                            + parallel.WORKER_BOOT)
    real(k, attempt_id, action, token)
    while how.endswith("-begun") and not begun.exists():
        time.sleep(0.05)
    os._exit(9)
if how != "none":
    parallel._spawn = spawn
print(parallel.serve(Kernel(sys.argv[2]), until_idle=False))
"""


def slow(files: dict, seconds: float = 3) -> dict:
    out = impl_writes(files)
    out["turns"][0]["sleep"] = seconds
    return out


class Case(test_projects.Case):
    def seats(self, *slots: dict, **more) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["agent"]["slots"] = list(slots)
        cfg["parallel_attempts"] = len(slots)
        cfg.update(more)
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def item(self, title: str = "SIA work") -> int:
        return self.home.file_and_approve(title=title, body="Acceptance: done.")

    def runs(self) -> dict[int, dict]:
        return {a["item"]["number"]: a for a in self.home.attempts() if a.get("item")}

    def span(self, run: str) -> tuple[datetime, datetime]:
        at = {e["event"]: datetime.fromisoformat(e["time"]) for e in self.home.events() if e.get("attempt") == run
              and e["event"] in ("attempt_started", "attempt_ended")}
        return at["attempt_started"], at["attempt_ended"]

    def overlap(self, one: int, two: int) -> bool:
        (a, b), (c, d) = (self.span(self.runs()[n]["id"]) for n in (one, two))
        return a < d and c < b

    def front(self, implementers: dict, *slots: dict) -> None:
        self.home.setup(implementers, parallel=2)
        self.seed({"README.md": "front end\n", "app.txt": "old\n"})
        self.register()
        self.seats(*(slots or (FAKE, FRONT)))


class EachOnItsOwnSeat(Case):
    def test_a_project_waits_for_its_own_seat_and_sia_for_its_own(self):
        self.front({1: slow({"app.txt": "one\n"}), 2: impl_writes({"app.txt": "two\n"}),
                    3: slow({"sia/three.py": "X = 3\n"}), 4: impl_writes({"sia/four.py": "X = 4\n"})})
        one, two = self.file_for(title="Home page"), self.file_for(title="List page")
        three, four = self.item("SIA A"), self.item("SIA B")
        self.serve()
        runs = self.runs()
        self.assertEqual({n: (a["status"], a["slot"]) for n, a in runs.items()},
                         {one: ("succeeded", 1), two: ("succeeded", 1),
                          three: ("succeeded", 0), four: ("succeeded", 0)})
        self.assertTrue(self.overlap(one, three), "each side works on its own")
        self.assertFalse(self.overlap(one, two))
        self.assertFalse(self.overlap(three, four))
        self.assertEqual(runs[one]["programs"], FAKE, "no agency mixed into the programs")
        self.assertIn("Seats: SIA 1 (slots with no agency or with sia; projects with no seat use them too), front 1.", self.home.sia("status", "--all").stdout)

    def test_a_project_without_seats_uses_the_common_pool(self):
        self.front({1: impl_writes({"app.txt": "one\n"}), 2: impl_writes({"sia/two.py": "X = 2\n"})},
                   FAKE, {**FAKE, "agency": "nobody"})
        one, two = self.file_for(), self.item()
        self.serve()
        self.assertEqual({n: (a["status"], a["slot"]) for n, a in self.runs().items()},
                         {one: ("succeeded", 0), two: ("succeeded", 0)})
        self.assertIn("nobody 1 (this project is not registered; left empty)", self.home.sia("status", "--all").stdout)

    def test_a_run_stopped_half_way_comes_back_on_its_agencys_seat(self):
        self.front({1: impl_writes({"app.txt": "one\n"}, ask="Which color?"), 2: impl_writes({"list.txt": "two\n"})})
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["decision_maker"] = {"kind": "cli"}
        f.write_text(json.dumps(cfg, ensure_ascii=False))
        one, two = self.file_for(title="Home page"), self.file_for(title="List page")
        self.serve(expect=3)  # the first stops on a question, and the seat frees up for the second
        self.assertEqual({n: a["status"] for n, a in self.runs().items()}, {one: "waiting", two: "succeeded"})
        self.assertEqual(self.home.sia("answer", "1", "blue").returncode, 0)
        self.serve()
        self.assertEqual((self.runs()[one]["status"], self.runs()[one]["slot"]), ("succeeded", 1))


class WhatIsDoneFirst(Case):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        test_picking.with_code(cls)

    def setUp(self) -> None:
        super().setUp()
        self.home.cleanup()
        self.home = test_picking.Home()
        self.addCleanup(self.home.cleanup)

    def picking(self, implementers: dict) -> None:
        self.home.setup_picking(test_picking.picker(), {"max_empty_rounds": 1}, implementers=implementers)
        self.seed({"README.md": "front end\n", "app.txt": "old\n"})
        self.register()
        self.seats(FAKE, FRONT)

    def test_sias_own_seat_picks_work_while_the_projects_queue_waits_for_the_projects_seat(self):
        self.picking({1: slow({"app.txt": "one\n"}, 8), 2: impl_writes({"app.txt": "two\n"})})
        one, two = self.file_for(title="Home page"), self.file_for(title="List page")
        self.serve()
        pick = self.home.picking_runs()
        self.assertEqual({a["slot"] for a in pick}, {0})
        started = {e["attempt"]: e["time"] for e in self.home.events("attempt_started")}
        self.assertLess(started[pick[0]["id"]], started[self.runs()[two]["id"]], "picking started while the project's second Order was still queued")
        self.assertEqual(self.runs()[one]["status"], "succeeded")

    def test_an_idle_project_seat_is_not_used_for_picking_and_sias_items_come_before_it(self):
        self.picking({1: slow({"sia/one.py": "X = 1\n"}), 2: impl_writes({"sia/two.py": "X = 2\n"})})
        one, two = self.item("SIA A"), self.item("SIA B")
        self.serve()
        order = [(a.get("kind"), (a["item"] or {}).get("number"), a["slot"]) for a in self.home.attempts()]
        self.assertEqual(order, [(None, one, 0), (None, two, 0), ("picking", None, 0)])

    def test_a_project_on_the_common_pool_comes_before_picking(self):
        self.picking({1: impl_writes({"app.txt": "one\n"}), 2: impl_writes({"sia/two.py": "X = 2\n"})})
        self.seats(FAKE, {**FAKE, "agency": "other"})
        one, two = self.file_for(), self.item()
        self.serve()
        self.assertEqual([(a.get("kind"), (a["item"] or {}).get("number")) for a in self.home.attempts()],
                         [("project", one), (None, two), ("picking", None)])


class GatesPerAgency(Case):
    def blocked(self, *programs: str) -> None:
        f = self.home.kernel / "state" / "programs.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({p: {"until": time.time() + 3600, "attempt": "a-0000"} for p in programs}))

    def try_with(self, blocked: str, **how) -> set[int]:
        self.front({1: impl_writes({"app.txt": "one\n"}), 2: impl_writes({"sia/two.py": "X = 2\n"})},
                   FAKE, {**CODEX, "agency": "front"})
        self.blocked(blocked)
        self.file_for(), self.item()
        said = self.serve(expect=3).stdout
        self.assertIn("SIA paused new work for", said, "an approved Order waits for that seat")
        self.assertNotIn("No approved work is left", said)
        return set(self.runs())

    def test_the_projects_seat_gated_sia_goes_on(self):
        self.assertEqual(self.try_with("fake-codex"), {2})

    def test_sias_seat_gated_the_project_goes_on(self):
        self.assertEqual(self.try_with("fake"), {1})

    def test_an_idle_sia_does_not_call_the_queue_empty_while_an_order_waits_for_a_shut_seat(self):
        self.front({1: impl_writes({"app.txt": "one\n"}), 2: impl_writes({"sia/two.py": "X = 2\n"})}, FAKE, {**CODEX, "agency": "front"})
        self.blocked("fake-codex")
        idle = lambda: [e["text"] for e in self.home.decision_log() if "SIA can start no new work now" in e.get("text", "")]  # noqa: E731
        empty = lambda: [e["text"] for e in self.home.decision_log() if "The queue is empty" in e.get("text", "")]  # noqa: E731
        serve = self.home.background("serve")
        self.addCleanup(serve.kill)
        self.home.wait_for(empty)
        two = self.item()
        self.home.wait_for(lambda: self.runs().get(two, {}).get("status") == "succeeded" and len(empty()) == 2)
        self.file_for(), self.item()
        self.home.wait_for(idle)
        self.assertEqual((len(empty()), len(self.runs())), (2, 2))
        self.home.sia("stop")
        serve.communicate(timeout=60)

    def test_with_every_seat_gated_sia_stays_up_round_after_round(self):
        self.front({1: impl_writes({"sia/one.py": "X = 1\n"})}, FAKE, {**CODEX, "agency": "front"})
        self.blocked("fake", "fake-codex")
        self.item()
        serve = self.home.background("serve")
        self.addCleanup(serve.kill)
        self.home.wait_for(lambda: self.home.events("dispatch_paused"))
        beat = self.home.kernel / "state" / "dispatcher-heartbeat"
        for _ in range(3):
            last = beat.stat().st_mtime_ns
            self.home.wait_for(lambda: serve.poll() is not None or beat.stat().st_mtime_ns > last)
        self.assertIsNone(serve.poll(), "it ended by itself")
        self.assertEqual(self.home.sia("stop").returncode, 0)
        out, err = serve.communicate(timeout=60)
        self.assertEqual((serve.returncode, self.home.attempts()), (0, []), out + err)
        self.assertIn("paused new work for fake Claude", self.serve(expect=3).stdout)


class AnotherProgramTakesOver(unittest.TestCase):
    """`sia start --agent` in a home that is there: which seats it gets, and what else in the config goes with them."""
    CURSOR, GEMINI, MIXED = ({"implementer": x, "reviewer": y} for x, y in (("cursor",) * 2, ("antigravity",) * 2, ("cursor", "claude-code")))
    OWN = {"base_url": "https://generativelanguage.googleapis.com", "key_file": "/k", "model": "gemini-4-hydrogen",
           "limits": {"per_call": 1, "per_run": 1, "per_day": 1}}

    def begun(self, *pairs, status="stopped") -> list[dict]:
        return [{"id": f"a-{i:04}", "status": status, "programs": pair} for i, pair in enumerate(pairs, 1)]

    def test_it_gets_a_seat_for_each_place_and_what_began_before_keeps_one_behind_them(self):
        cursor, gemini, mixed = self.CURSOR, self.GEMINI, self.MIXED
        for places, had, not_over, then in (
                (1, [cursor], [], [gemini]), (3, [cursor], [], [gemini] * 3), (3, [gemini], [], [gemini]), (1, [cursor, mixed], [], [gemini]),
                (2, [cursor, mixed], self.begun(cursor, gemini, cursor, mixed), [gemini, gemini, cursor, mixed]),
                (1, [cursor], self.begun(mixed), [gemini]),  # Claude Code has no seat, so that Run cannot go on now either
                (1, [cursor], self.begun({"implementer": "cursor"}), [gemini, {"implementer": "cursor", "reviewer": "antigravity"}]),
                (1, [cursor], self.begun(cursor, status="failed"), [gemini]),
                (1, [mixed, gemini], [{"id": "a-0001", "status": "running"}], [gemini, mixed])):  # which of them it takes is not written down yet
            with self.subTest(places=places, had=had, not_over=not_over):
                for seats_now in (had, then):  # a second time changes nothing
                    self.assertEqual(seats.handed_to("antigravity", places, seats_now, seats.others_of("antigravity", not_over, seats_now)), then)

    def test_seats_of_agencies_stay_as_many_and_stay_theirs(self):
        had = [self.CURSOR, {**self.MIXED, "agency": "front"}]
        self.assertEqual(seats.handed_to("antigravity", 2, had, [self.CURSOR]), [self.GEMINI, {**self.GEMINI, "agency": "front"}])

    def test_new_work_takes_a_seat_kept_for_an_old_run_only_while_the_program_can_do_none(self):
        team = agents.Team(seats.handed_to("antigravity", 2, [self.CURSOR], [self.CURSOR]), {"antigravity": None, "cursor": None})
        self.assertEqual((team.first(1), team.first(2), team.first(3)), ({"antigravity"}, {"antigravity"}, {"antigravity", "cursor"}))
        for busy, spent, program in ((set(), set(), "antigravity"), ({0}, set(), "antigravity"), ({1}, set(), "antigravity"),
                                     ({0}, {"antigravity"}, "cursor")):
            team.assign(run := {}, busy, spent)
            self.assertEqual(run["programs"]["implementer"], program, (busy, spent))

    def then(self, raw: dict, *not_over) -> dict:
        return start.handed_to(SimpleNamespace(runs=SimpleNamespace(current=lambda: self.begun(*not_over))), "antigravity", raw)

    def test_the_keeper_is_asked_with_its_model_when_nobody_else_could_judge_any_more(self):
        claude = {"slots": [dict.fromkeys(("implementer", "reviewer"), "claude-code")]}
        for judging, own, models in (({"mode": "on"}, self.OWN, {"keeper": "gemini-4-hydrogen"}), ({"mode": "off"}, self.OWN, None), (None, self.OWN, None),
                                    ({"mode": "on"}, {**self.OWN, "models": {"reviewer": "x"}}, {"reviewer": "x", "keeper": "gemini-4-hydrogen"}),
                                    ({"mode": "on"}, {**self.OWN, "models": {"keeper": "x"}}, {"keeper": "x"}), ({"mode": "on"}, {"models": 7}, 7)):
            with self.subTest(judging=judging, own=own):
                raw = {"agent": claude, "antigravity": own, "keeper": judging, "limits": {"x": 1}}
                now = self.then(raw)
                self.assertEqual(now, {**raw, "agent": {"slots": [self.GEMINI]}, "antigravity": {**own, "models": models} if models else own})
                self.assertEqual(self.then(now), now)
        self.assertNotIn("antigravity", self.then({"agent": claude, "keeper": {"mode": "on"}}))
        now = self.then({"agent": claude, "antigravity": self.OWN, "keeper": {"mode": "on"}}, *claude["slots"])  # a seat is kept for a Run of Claude's
        self.assertEqual(now["agent"]["slots"], [self.GEMINI, *claude["slots"]])
        for places, judge in ((1, ("antigravity", "gemini-4-hydrogen")), (2, ("claude-code", ""))):
            self.assertEqual(keeper.judge(SimpleNamespace(agent=limits.agent_of(now), parallel_attempts=places)), judge)
        now["antigravity"] = self.OWN  # nobody of those that new work takes first can judge
        self.assertEqual(keeper.judge(SimpleNamespace(agent=limits.agent_of(now), parallel_attempts=1)), ("claude-code", ""))
        unjudged = {"agent": {"slots": [self.CURSOR]}, "keeper": {"mode": "on"}, "antigravity": self.OWN}  # Cursor without a model for it
        self.assertEqual(self.then(unjudged)["antigravity"], self.OWN)

    def test_a_config_that_is_written_wrong_is_left_as_it_is(self):
        for raw in ({"agent": {"slots": []}}, {"agent": {"slots": [{"implementer": 3}]}}, {"agent": {"slots": [self.CURSOR]}, "parallel_attempts": "2"}):
            self.assertIs(self.then(raw), raw)
        self.assertIs(self.then(raw := {"agent": {"adapter": "antigravity"}}), raw, "it does all the work already, in the older form")
        with self.assertRaisesRegex(ConfigError, "that it does not know"):
            agents.from_config({"adapter": ["cursor"]})
        self.assertEqual(self.then({"agent": {"adapter": "cursor", "behaviors": {}}, "parallel_attempts": 2}),
                         {"agent": {"behaviors": {}, "slots": [self.GEMINI] * 2}, "parallel_attempts": 2})
        for agent in (None, "cursor", {}):
            self.assertEqual(self.then({"agent": agent})["agent"], {"slots": [self.GEMINI]})


class BadConfig(Case):
    def test_wrong_seats_are_refused_in_plain_words(self):
        self.home.setup({}, parallel=2)
        for slots, parallel, said in (([FAKE, FRONT], 3, "must match exactly"), ([FRONT], 1, "Leave at least one for SIA"),
                                      ([FRONT, FRONT], 2, "Leave at least one for SIA"),
                                      ([FAKE, {**FAKE, "agency": 3}], 2, "a list of slots")):
            self.seats(*slots, parallel_attempts=parallel)
            r = self.home.sia("serve", "--until-idle")
            self.assertNotEqual(r.returncode, 0, slots)
            self.assertIn(said, r.stdout + r.stderr)

    def test_a_misspelt_key_or_a_name_no_project_can_have_is_refused(self):
        self.home.setup({}, parallel=2)
        for slot, said in (({**FAKE, "agancy": "front"}, "agancy"), ({**FAKE, "agency": "Front Desk"}, "Front Desk")):
            self.seats(FAKE, slot)
            r = self.home.sia("serve", "--until-idle")
            self.assertNotEqual(r.returncode, 0, slot)
            self.assertIn(said, r.stdout + r.stderr)

    def test_the_agency_name_is_not_taken_for_a_program(self):
        self.home.setup({}, parallel=2)
        self.seats(FAKE, FRONT)
        from kernel.supervisor import Kernel
        self.assertEqual(project_flow._programs(Kernel(self.home.path), {}), {"fake"})


class BrokenWhileServing(Case):
    """The config broken while SIA runs: the dispatcher goes on with the config from before the change, says so, and does not crash."""

    def check(self, broken: str, slots: tuple = (FAKE, FRONT)) -> None:
        self.home.setup({n: impl_writes({f"sia/n{n}.py": f"X = {n}\n"}) for n in (1, 2)}, parallel=2)
        self.seats(*slots)
        f = self.home.kernel / "config.json"
        good = f.read_text()
        p = self.home.background("serve")
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        self.home.wait_for(lambda: (self.home.kernel / "records" / "events.jsonl").exists()
                           and self.home.events("login_check_passed"))
        f.write_text(broken if broken.startswith("{{") else json.dumps({**json.loads(good), **json.loads(broken)}))
        self.home.wait_for(lambda: self.home.events("config_reload_failed"))
        if broken == "{{":  # when it cannot even be read, `sia approve` refuses by itself: only check that the dispatcher lives and says so clearly
            time.sleep(3)
            self.assertIsNone(p.poll())
            self.assertIn("The Kernel config has an error now", self.home.sia("status", "--all").stdout)
            return
        one = self.item("approved after the config broke")
        self.home.wait_for(lambda: self.runs().get(one, {}).get("status") == "succeeded", 90)
        self.assertIn("The Kernel config has an error now", self.home.sia("status", "--all").stdout)
        self.assertEqual(len(self.home.events("config_reload_failed")), 1)
        f.write_text(good)
        self.home.wait_for(lambda: self.home.events("config_reloaded"))
        two = self.item("approved after the config was fixed")
        self.home.wait_for(lambda: self.runs().get(two, {}).get("status") == "succeeded", 90)
        self.assertNotIn("The Kernel config has an error now", self.home.sia("status", "--all").stdout)
        self.home.sia("stop")
        out, err = p.communicate(timeout=60)
        self.assertNotIn("Traceback", out + err)
        self.assertFalse((self.home.kernel / "state" / "config-in-use.json").exists())

    def test_seats_that_do_not_add_up(self):
        self.check('{"parallel_attempts": 3}')

    def test_a_bad_number_with_no_seats_assigned(self):
        self.check('{"parallel_attempts": 0}', (FAKE, FAKE))

    def test_not_even_json(self):
        self.check("{{", (FAKE, FAKE))


class ARunStartedWhileItIsBroken(Case):
    def test_mending_the_config_does_not_stop_it_and_it_sees_later_changes(self):
        work = slow({"sia/n1.py": "X = 1\n"}, 5)
        work["turns"][0]["cost"] = 0.6
        self.home.setup({1: work}, parallel=2, limits_={"per_attempt_usd": 5.0, "per_attempt_minutes": 10})
        f = self.home.kernel / "config.json"
        good = json.loads(f.read_text())
        p = self.home.background("serve")
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        self.home.wait_for(lambda: (self.home.kernel / "records" / "events.jsonl").exists()
                           and self.home.events("login_check_passed"))
        f.write_text(json.dumps({**good, "parallel_attempts": 0}))
        self.home.wait_for(lambda: self.home.events("config_reload_failed"))
        one = self.item()
        self.home.wait_for(lambda: self.home.events("call_started"))
        # Fixed, and the cost limit lowered at the same time: the running Run is not touched by "it was broken", and still sees the new limit
        f.write_text(json.dumps({**good, "limits": {**good["limits"], "per_attempt_usd": 0.5}}))
        self.home.wait_for(lambda: self.home.events("config_reloaded"))
        self.home.wait_for(lambda: self.runs()[one]["status"] != "running", 90)
        self.home.sia("stop")
        self.assertNotIn("Traceback", "".join(p.communicate(timeout=60)))
        a = self.runs()[one]
        self.assertEqual(a["status"], "limit_reached", a["reason"])

    def test_it_is_done_as_if_nothing_had_happened(self):
        self.home.setup({1: slow({"sia/n1.py": "X = 1\n"}, 5)}, parallel=2)
        f = self.home.kernel / "config.json"
        good = f.read_text()
        p = self.home.background("serve")
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        self.home.wait_for(lambda: (self.home.kernel / "records" / "events.jsonl").exists()
                           and self.home.events("login_check_passed"))
        f.write_text(json.dumps({**json.loads(good), "parallel_attempts": 0}))
        self.home.wait_for(lambda: self.home.events("config_reload_failed"))
        one = self.item()
        self.home.wait_for(lambda: self.home.events("call_started"))
        f.write_text(good)
        self.home.wait_for(lambda: self.runs()[one]["status"] != "running", 90)
        self.home.wait_for(lambda: self.runs()[one].get("phase") == "done", 90)
        self.home.sia("stop")
        self.assertNotIn("Traceback", "".join(p.communicate(timeout=60)))
        a = self.runs()[one]
        self.assertEqual((a["status"], a["resumes"]), ("succeeded", 0), a["reason"])


class WhenNothingNewCanStart(Case):
    """The real config is fine, but a process started from scratch would fail (say, the Codex login is gone); and a Kernel switch while the config is broken."""

    BOOT = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom pathlib import Path\n"
            "from kernel import kernels, limits, parallel\nfrom kernel.supervisor import Kernel\n"
            "k = Kernel(sys.argv[2]); flag = k.kernel_dir / 'flag'\n{}\n"
            "print(parallel.serve(k, until_idle=False))")

    def dispatcher(self, patch: str) -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, "-c", self.BOOT.format(patch), str(REPO), str(self.home.path)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=REPO)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        self.home.wait_for(lambda: (self.home.kernel / "records" / "events.jsonl").exists()
                           and self.home.events("login_check_passed"))
        return p

    def stop(self, p: subprocess.Popen) -> None:
        self.assertIsNone(p.poll(), "the dispatcher must not exit by itself")
        self.home.sia("stop")
        self.assertNotIn("Traceback", p.communicate(timeout=60)[0])

    def test_nothing_is_dispatched_until_it_is_mended(self):
        self.home.setup({1: impl_writes({"sia/n1.py": "X = 1\n"})}, parallel=2)
        p = self.dispatcher("from kernel import config, login_check\nlogin_check.RECHECK_SECONDS = 1\n"
                            "real = config.Config.startable\n"
                            "def startable(self, k):\n    if flag.exists(): raise limits.ConfigError('Codex login is gone')\n"
                            "    return real(self, k)\nconfig.Config.startable = startable")
        (self.home.kernel / "flag").write_text("")
        one = self.item()
        self.home.wait_for(lambda: "Codex login is gone" in json.dumps(self.home.decision_log(), ensure_ascii=False))
        time.sleep(3)
        self.assertEqual(self.home.attempts(), [])
        said = json.dumps(self.home.decision_log(), ensure_ascii=False).count("Codex login is gone")
        self.assertEqual(said, 1, "said once only")
        (self.home.kernel / "flag").unlink()
        self.home.wait_for(lambda: self.runs().get(one, {}).get("phase") == "done", 90)
        self.stop(p)

    def test_a_worker_that_cannot_start_does_not_leave_its_run_running(self):
        """It ends at once, or right before the Run's first step. Then a person reads why, also when it was tried again."""
        self.home.setup({n: impl_writes({f"sia/n{n}.py": "X = 1\n"}) for n in (1, 2)}, parallel=2)
        full = ("import sys; sys.path.insert(0, sys.argv[1]); from kernel import landing, parallel\n"
                "def drive(*_): raise OSError(28, 'No space left on device')\n"
                "landing.drive = drive; parallel.worker_main(*sys.argv[2:])")
        for boot, first, then in (("raise SystemExit(5)", "could not start", "could not start"),
                                  (full, "could not start.*No space left on device", "No space left on device")):
            with self.subTest(first):
                p = self.dispatcher(f"parallel.WORKER_BOOT = {boot!r}")
                one = self.item()
                stops = lambda: [e["reason"] for e in self.home.events("attempt_paused") if e["attempt"] == self.runs()[one]["id"]]
                self.home.wait_for(lambda: one in self.runs() and len(stops()) > 1)
                self.stop(p)
                self.assertRegex(stops()[0], first)
                self.assertRegex(stops()[1], then)

    def test_the_kernel_is_not_switched_while_the_config_is_broken(self):
        self.home.setup({}, parallel=2)
        p = self.dispatcher("def gone(k, target, why):\n    k.record.event('dispatcher_reexec', None, kernel=target.name)\n"
                            "    kernels.should_reexec = lambda k: None\n"
                            "kernels.reexec = gone\nkernels.should_reexec = lambda k: Path('k9') if flag.exists() else None")
        f = self.home.kernel / "config.json"
        good = f.read_text()
        f.write_text(json.dumps({**json.loads(good), "parallel_attempts": 0}))
        self.home.wait_for(lambda: self.home.events("config_reload_failed"))
        (self.home.kernel / "flag").write_text("")
        self.home.wait_for(lambda: self.home.events("kernel_switch_waiting"))
        time.sleep(1.5)
        self.assertEqual(len(self.home.events("kernel_switch_waiting")), 1)
        self.assertEqual(self.home.events("dispatcher_reexec"), [])
        self.assertIn("A Kernel switch waits for the fix too", self.home.sia("status", "--all").stdout)
        f.write_text(good)
        self.home.wait_for(lambda: self.home.events("dispatcher_reexec"))
        self.stop(p)

    def test_the_guard_says_why_the_restarted_dispatcher_left_again(self):
        from guard import __main__ as guard
        p = guard.Paths(self.home.path)
        sia = p.store / "k1" / "bin" / "sia"
        sia.parent.mkdir(parents=True)
        sia.write_text("print('SIA did not start: the Kernel config is wrong')\nraise SystemExit(2)\n")
        self.assertTrue(guard.apply_restart(p, "k1"))
        self.assertIn("the Kernel config is wrong", guard.why_it_left(p))
        with open(p.run_lock, "a") as lock:  # the service was faster, and its dispatcher works
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertTrue(guard.apply_restart(p, "k1"))
            self.assertEqual(guard.why_it_left(p), "")
        sia.write_text("import time; time.sleep(60)\n")
        self.addCleanup(lambda: (p.restarted.kill(), p.restarted.wait()))
        self.assertTrue(guard.apply_restart(p, "k1"))
        with mock.patch.object(guard, "START_WAIT_SECONDS", 1):
            self.assertEqual(guard.why_it_left(p), "")


class SwitchedOnWhileARunIsStarting(Case):
    def test_it_does_not_seat_itself_but_is_given_a_seat(self):
        self.home.setup({1: impl_writes({"app.txt": "one\n"})}, parallel=2)
        self.seed({"README.md": "front end\n", "app.txt": "old\n"})
        self.register()
        self.seats(FAKE, FAKE)
        one = self.file_for()
        code = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom kernel import parallel\n"
                "from kernel.supervisor import Kernel\nreal, boot = parallel._spawn, parallel.WORKER_BOOT\n"
                "def spawn(k, i, action, *more):\n"
                "    parallel.WORKER_BOOT = ('import time; time.sleep(6); ' if action == 'start' else '') + boot\n"
                "    return real(k, i, action, *more)\n"
                "parallel._spawn = spawn\nprint(parallel.serve(Kernel(sys.argv[2]), until_idle=False))")
        p = subprocess.Popen([sys.executable, "-c", code, str(REPO), str(self.home.path)], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, cwd=REPO)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        self.home.wait_for(lambda: self.runs() and self.home.events("worker_started"))
        self.seats(FAKE, FRONT)
        self.home.wait_for(lambda: self.runs()[one].get("phase") == "done"
                           or self.runs()[one]["status"] == "failed", 90)
        self.home.sia("stop")
        out = p.communicate(timeout=60)[0]
        self.assertNotIn("Traceback", out)
        a = self.runs()[one]
        self.assertEqual((a["status"], a["slot"]), ("succeeded", 1), a["reason"])
        self.assertTrue(a.get("seat_holder", {}).get("token"), "the dispatcher gave the seat; the Run did not sit down by itself")


# ====================================================================== the dispatcher dies at the moment that matters

class TheDispatcherDies(Case):
    """The dispatcher dies after writing the seat, before the supervisor takes over: the new dispatcher gives the seat to no one else and does not start the same Run twice."""

    def dispatcher(self, how: str = "none", delay: float = 0, takeover: float = 30) -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, "-c", DISPATCHER, str(REPO), str(self.home.path), how, str(delay),
                              str(takeover)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=REPO)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait(), p.stdout.close()))
        return p

    def stop(self, p: subprocess.Popen) -> None:
        self.home.sia("stop")
        p.wait(60)
        self.assertNotIn("Traceback", p.stdout.read())

    def done(self, n: int) -> bool:
        a = self.runs().get(n)
        return bool(a) and a["status"] in ("succeeded", "failed") and a.get("phase", "done") == "done"

    def at(self, kind: str, run: str) -> list[int]:
        """The record's position (times are only to the second, not enough to tell the order)."""
        return [i for i, e in enumerate(self.home.events()) if e["event"] == kind and e.get("attempt") == run]

    def waiting_run(self) -> tuple[int, int]:
        """One Run stopped on a question that is now answered; another Order is queued for the same seat."""
        self.front({1: impl_writes({"app.txt": "one\n"}, ask="Which color?"), 2: impl_writes({"list.txt": "two\n"})})
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["decision_maker"] = {"kind": "cli"}
        f.write_text(json.dumps(cfg, ensure_ascii=False))
        one = self.file_for(title="Home page")
        self.serve(expect=3)
        two = self.file_for(title="List page")
        self.home.sia("answer", "1", "blue")
        return one, two

    def test_killed_after_starting_a_resume_worker(self):
        one, two = self.waiting_run()
        dead = self.dispatcher("resume-after", delay=4)
        self.assertEqual(dead.wait(60), 9)
        self.assertIsNone(self.runs()[one]["seat_holder"]["worker"], "killed too early: the supervisor has not taken over")
        p = self.dispatcher()
        self.home.wait_for(lambda: self.done(one) and self.done(two), 120)
        self.stop(p)
        first = self.runs()[one]
        self.assertEqual(first["status"], "succeeded", first["reason"])
        self.assertEqual([e["action"] for e in self.home.events("worker_started") if e["attempt"] == first["id"]],
                         ["start", "resume"], "the same Run was not started again")
        self.assertLess(self.at("attempt_ended", first["id"])[0],
                        self.at("attempt_started", self.runs()[two]["id"])[0], "the seat was not given to another")
        self.assertEqual(self.runs()[two]["slot"], 1)

    def test_killed_after_starting_a_new_run(self):
        self.front({1: impl_writes({"app.txt": "one\n"}), 2: impl_writes({"app.txt": "two\n"})})
        one, two = self.file_for(title="Home page"), self.file_for(title="List page")
        dead = self.dispatcher("start-after", delay=4)
        self.assertEqual(dead.wait(60), 9)
        first = self.runs()[one]["id"]
        p = self.dispatcher()
        self.home.wait_for(lambda: self.done(one) and self.done(two), 120)
        self.stop(p)
        # Recorded as a crash, then carried on by itself once (ADR-0033); it used to wait for the person.
        a = self.runs()[one]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertEqual([e["cause"] for e in self.home.events("self_resumed")], ["crash"])
        self.assertEqual([e["action"] for e in self.home.events("worker_started") if e["attempt"] == first],
                         ["start", "resume"], "the same Run was not started an extra time")
        self.assertEqual(len(self.at("attempt_resumed", first)), 1)
        self.assertLess(self.at("worker_code", first)[0], self.at("attempt_started", self.runs()[two]["id"])[0],
                        "the seat goes to another only after the earlier supervisor came and left")

    def test_killed_when_a_new_run_has_just_got_its_process(self):
        """That process works on. Somebody looks at that moment, as an open page does every few seconds, and finds no crash."""
        self.front({1: impl_writes({"app.txt": "one\n"})})
        one = self.file_for(title="Home page")
        dead = self.dispatcher("start-begun", delay=4)
        self.assertEqual(dead.wait(60), 9)
        self.home.sia("status")
        p = self.dispatcher()
        self.home.wait_for(lambda: self.done(one), 120)
        self.stop(p)
        self.assertEqual(self.runs()[one]["status"], "succeeded", self.runs()[one]["reason"])
        self.assertEqual([self.home.events(x) for x in ("attempt_paused", "self_resumed", "seat_lost")], [[], [], []])

    def test_killed_before_the_worker_even_started(self):
        one, two = self.waiting_run()
        dead = self.dispatcher("resume-before", takeover=3)
        self.assertEqual(dead.wait(60), 9)
        p = self.dispatcher(takeover=3)
        self.home.wait_for(lambda: self.done(one) and self.done(two), 120)
        self.stop(p)
        self.assertEqual(self.runs()[one]["status"], "succeeded")

    def test_a_worker_that_shows_up_too_late_touches_nothing(self):
        one, two = self.waiting_run()
        dead = self.dispatcher("resume-after", delay=10, takeover=2)
        self.assertEqual(dead.wait(60), 9)
        p = self.dispatcher(takeover=2)
        self.home.wait_for(lambda: self.done(one) and self.done(two), 120)
        self.home.wait_for(lambda: self.home.events("seat_lost"), 30)
        self.stop(p)
        self.assertEqual([e["attempt"] for e in self.home.events("seat_lost")], [self.runs()[one]["id"]])
        self.assertEqual(len(self.at("attempt_resumed", self.runs()[one]["id"])), 1)

    def test_a_worker_that_dies_before_taking_over_gives_the_seat_back(self):
        self.front({1: impl_writes({"app.txt": "one\n"}), 2: impl_writes({"app.txt": "two\n"})})
        one, two = self.file_for(title="Home page"), self.file_for(title="List page")
        code = DISPATCHER.replace("if how != \"none\":", "def spawn(k, attempt_id, action, token=None):\n"
                                  "    boot = parallel.WORKER_BOOT\n"
                                  "    if attempt_id == 'a-0001':\n        parallel.WORKER_BOOT = 'raise SystemExit(5)'\n"
                                  "    p = real(k, attempt_id, action, token)\n    parallel.WORKER_BOOT = boot\n"
                                  "    return p\nif True:")
        with mock.patch.object(sys.modules[__name__], "DISPATCHER", code):
            p = self.dispatcher()
        self.home.wait_for(lambda: self.done(two), 120)
        self.stop(p)
        self.assertEqual(self.runs()[one]["status"], "stopped")


class ShrinkingUnderARun(Case):
    def test_a_running_run_keeps_its_seat_until_it_ends(self):
        self.home.setup({1: slow({"sia/one.py": "X = 1\n"}, 6), 2: slow({"sia/two.py": "X = 2\n"}, 6),
                         3: impl_writes({"sia/three.py": "X = 3\n"})}, parallel=3)
        self.seats(FAKE, FAKE, FRONT)
        one, two = self.item("A"), self.item("B")
        p = self.home.background("serve")
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        self.home.wait_for(lambda: {a.get("slot") for a in self.runs().values()} == {0, 1})
        self.seats(FAKE, FRONT)
        three = self.item("C")
        self.home.wait_for(lambda: len(self.runs()) == 3 and all(
            a["status"] == "succeeded" and a.get("phase") == "done" for a in self.runs().values()), 180)
        self.home.sia("stop")
        runs = self.runs()
        self.assertEqual([runs[n]["resumes"] for n in (one, two, three)], [0, 0, 0], "nothing was cut off")
        self.assertEqual(runs[three]["slot"], 0)
        self.assertFalse(self.overlap(one, three), "SIA has only one seat left: wait for it to free up")
        self.assertTrue(self.home.events("config_reloaded"))


# ====================================================================== the rules for picking a place (no processes started)

class Choosing(unittest.TestCase):
    def room(self, slots: list[dict], *attempts: dict, live=(), capacity: int | None = None):
        k = SimpleNamespace(runs=SimpleNamespace(current=lambda also: list(attempts)))
        return seats.room(k, SimpleNamespace(parallel_attempts=capacity or len(slots)),
                          agents.from_config({"slots": slots}), set(live), set())

    def run_(self, n: int, status: str = "running", slot: int | None = None, project: str | None = None, **more) -> dict:
        a = {"id": f"a-{n:04d}", "status": status, "item": {"number": n, **({"project": project} if project else {})}}
        return {**a, **({} if slot is None else {"slot": slot}), **more}

    def test_a_resumed_run_takes_any_free_seat_of_its_agency(self):
        r = self.room([FAKE, CODEX, FRONT], self.run_(1, slot=0))
        mine = self.run_(2, "stopped", slot=0, programs=FAKE)
        self.assertEqual(r.resume_seat(mine), 1, "a seat of the other program will do too: seats only bound concurrency")
        theirs = self.run_(3, "stopped", slot=0, project="front")
        self.assertEqual(r.resume_seat(theirs), 2)
        full = self.room([FAKE, FRONT], self.run_(1, slot=1, project="front"))
        self.assertIsNone(full.resume_seat(theirs), "its own seats are taken: wait; SIA's are not lent")

    def test_a_seat_of_two_programs_takes_work_while_one_of_them_cannot_log_in(self):
        r = self.room([{"implementer": "fake", "reviewer": "fake-codex"}])
        for kind, starts in (("login", 0), ("quota", 0), ("failures", None)):
            gate = {"fake": SimpleNamespace(kind=kind)}
            self.assertEqual((r.new_seat("sia", gate), r.can_start(gate)), (starts, starts is not None), kind)

    def test_a_run_whose_worker_is_still_coming_is_not_started_again(self):
        coming = self.run_(1, "waiting", slot=1, project="front", seat_holder={
            "token": "t", "dispatcher": {"pid": 1, "began": {"1": "0.000000"}}, "at": time.time(), "worker": None})
        r = self.room([FAKE, FRONT, FRONT], coming)
        self.assertIsNone(r.resume_seat(coming), "even with a free seat, the same Run must not be started twice")
        self.assertEqual(r.new_seat("front", {}), 2)

    def test_a_run_whose_agency_lost_all_its_seats_comes_back_on_the_common_pool(self):
        r = self.room([FAKE, {**FAKE, "agency": "other"}])
        self.assertEqual(r.resume_seat(self.run_(3, "stopped", slot=1, project="front")), 0)

    def test_more_running_than_seats_admits_nobody(self):
        r = self.room([FAKE, FRONT], self.run_(1, slot=0), self.run_(2, slot=0), self.run_(4))
        self.assertTrue(r.full)
        self.assertIsNone(r.new_seat("front", {}))

    def test_who_is_still_sitting(self):
        now, me = time.time(), processes.name({}, "pid", os.getpid())
        namesake = {**me, "began": {str(os.getpid()): "0.000000"}}

        def a(**h):
            return self.run_(1, "stopped", slot=0, seat_holder={
                "token": "t", "dispatcher": {"pid": 1, "began": {"1": "0.000000"}}, "at": now, "worker": None, **h})
        self.assertTrue(seats.occupied(a(), set()), "another dispatcher just started it; the supervisor may be on its way")
        self.assertFalse(seats.occupied(a(at=now - 60), set()), "waited too long")
        self.assertFalse(seats.occupied(a(dispatcher=me), set()), "I started it, and it has exited")
        self.assertTrue(seats.occupied(a(dispatcher=me), {"a-0001"}))
        self.assertTrue(seats.occupied(a(dispatcher=namesake), set()),
                        "same id as mine but not me: the system gave the earlier dispatcher's id to me")
        self.assertTrue(seats.occupied(a(at=0, worker=me), set()))
        self.assertFalse(seats.occupied(a(worker=namesake), set()), "the system reused the process id")
        for born, sits in ((in_words(os.getpid()), True), (BEFORE_IN_WORDS, False)):  # as the Kernel of an older Run writes it
            self.assertEqual(seats.occupied(a(at=0, worker={"pid": os.getpid(), "born": born}), set()), sits, born)

    def test_wrong_configurations(self):
        cfg = SimpleNamespace(parallel_attempts=2)
        seats.check(cfg, agents.from_config({"slots": [FAKE]}))
        seats.check(cfg, agents.from_config({"slots": [{**FAKE, "agency": "sia"}, FRONT]}))
        with self.assertRaises(ConfigError):
            seats.check(cfg, agents.from_config({"slots": [FAKE, FAKE, FRONT]}))


class SittingDown(unittest.TestCase):
    """After the look at the start of this round and before sitting down, someone got there first: look again under the lock, and do not overwrite what they wrote."""

    def setUp(self) -> None:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        (Path(d.name) / "state").mkdir()
        self.saved: list[dict] = []
        self.runs = [{"id": "a-0001", "status": "stopped", "slot": 0, "programs": FAKE, "item": {"number": 1}},
                     {"id": "a-0002", "status": "stopped", "slot": 0, "programs": FAKE, "item": {"number": 2}}]
        self.k = SimpleNamespace(kernel_dir=Path(d.name), runs=SimpleNamespace(
                                     current=lambda also: json.loads(json.dumps(self.runs)),
                                     get=lambda i: next(a for a in self.k.runs.current(()) if a["id"] == i),
                                     in_one_hand=nullcontext, save=self.saved.append), record=SimpleNamespace(event=lambda *a, **b: None))
        self.room = seats.room(self.k, SimpleNamespace(parallel_attempts=2),
                               agents.from_config({"slots": [FAKE, FRONT]}), set(), set())

    def sits(self) -> bool:
        return self.room.sit("a-0001", 0)[0]

    def test_nobody_got_there_first(self):
        self.assertTrue(self.sits())
        self.assertEqual(self.saved[0]["seat_holder"]["dispatcher"]["pid"], os.getpid())

    def test_the_run_was_just_taken_over(self):
        self.runs[0]["seat_holder"] = {"token": "t", "dispatcher": {"pid": 1, "began": {"1": "0.000000"}}, "at": 0,
                                       "worker": processes.name({}, "pid", os.getpid())}
        self.assertFalse(self.sits())
        self.assertEqual(self.saved, [])

    def test_the_run_just_started_running(self):
        for who in ({"supervisor_pid": 1}, {"supervisor_pid": os.getpid(), "began": {str(os.getpid()): BEFORE}}):
            with self.subTest(who):
                self.runs[0].update(status="running", **who)
                self.assertFalse(self.sits())

    def test_the_seat_was_just_taken_by_another_run(self):
        self.runs[1]["status"] = "running"
        self.assertFalse(self.sits())
        self.assertEqual(self.saved, [])


if __name__ == "__main__":
    unittest.main()
