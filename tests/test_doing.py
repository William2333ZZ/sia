"""What goes on at a station, read from what the program there prints (kernel/doing.py), and how `sia status` says it.

    python3 -m unittest tests.test_doing
"""

import json
import os
import re
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from kernel import agents, doing, status
from kernel.doing import Step
from tests.test_status import MadeUp

RUN, SECRET = "a-0012", "sk-ant-api03-" + "x" * 40
IMPL = f"/home/me/sia-home/work/{RUN}/impl"
GUIDE = f"/x/run/{RUN}/002-implementer/home/.grok/installed-plugins/pstack-0f15/skills/principle-fix-root-causes/SKILL.md"


def lines(*all_: dict) -> bytes:
    return b"".join(json.dumps(x, separators=(",", ":")).encode() + b"\n" for x in all_)


def cursor(*steps: tuple) -> bytes:
    """Cursor's output: (tool, arguments, second it began, second it ended or None while it goes on), in the order of time."""
    told = []
    for n, (tool, args, began, ended) in enumerate(steps):
        call = {tool: {"args": args}} if tool.endswith("ToolCall") else {
            "function": {"name": tool, "arguments": json.dumps(args)}, "startedAtMs": str(began * 1000)}
        told.append((began, {"type": "tool_call", "subtype": "started", "call_id": f"c{n}", "tool_call": call, "timestamp_ms": began * 1000}))
        if ended is not None:
            told.append((ended, {"type": "tool_call", "subtype": "completed", "call_id": f"c{n}", "tool_call": call, "timestamp_ms": ended * 1000}))
    out = [{"type": "system", "subtype": "init"}]
    for _, line in sorted(told, key=lambda x: x[0]):
        out += [{"type": "thinking", "subtype": "delta", "text": '{"type":"tool_call" is not one here'}, line]
    return lines(*out)


def claude(*messages: tuple) -> bytes:
    """Claude Code's output: (second, what). what: steps that begin [(tool, arguments)], a step that ends (its number), or the
    beginning or the end of a step's task ("task_started", its number)."""
    out, n = [], 0
    for at, what in messages:
        when = datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.250Z")
        if isinstance(what, tuple):
            out.append({"type": "system", "subtype": what[0], "tool_use_id": f"t{what[1]}", "written_at": when})
        elif isinstance(what, int):
            out.append({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"t{what}", "content": "tool_use"}]}, "timestamp": when})
        else:
            out.append({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"t{n + i}", "name": tool, "input": args}
                                                                     for i, (tool, args) in enumerate(what)]}, "timestamp": when})
            n += len(what)
    return lines(*out)


def told(out: bytes, program: str = "cursor") -> doing.Doing | None:
    return doing.told(agents.STEPS[program](out), RUN)


class Steps(unittest.TestCase):
    def test_each_step_of_cursor_with_its_subject(self):
        d = told(cursor(
            ("readToolCall", {"path": GUIDE}, 10, 11), ("readToolCall", {"path": f"{IMPL}/src/app.py"}, 20, 20),
            ("readToolCall", {"path": f"{IMPL}/README.md", "offset": 5}, 20, 21), ("grep", {"pattern": "def main"}, 30, 31),
            ("search_replace", {"file_path": f"{IMPL}/src/app.py", "old_string": SECRET, "new_string": "y"}, 40, 41),
            ("shellToolCall", {"command": f"TOKEN={SECRET} npm test", "description": "Run the tests"}, 50, None)))
        self.assertEqual([(s.does, s.about, s.at) for s in d.last], [
            ("guide", ("principle-fix-root-causes",), 10), ("reads", ("src/app.py", "README.md"), 20), ("searches", ("def main",), 30),
            ("changes", ("src/app.py",), 40)])
        self.assertEqual((d.steps, d.going), (6, (Step("runs", ("Run the tests",), 50),)))

    def test_a_guide_is_what_the_program_reads_of_its_own_and_no_file_of_the_project(self):
        ours = f"{IMPL}/kernel/vendor/pstack/skills/arena/SKILL.md"
        d = told(cursor(("readToolCall", {"path": ours}, 10, 11), ("search_replace", {"file_path": ours}, 20, 21), ("search_replace", {"file_path": GUIDE}, 30, None)))
        name = ("kernel/vendor/pstack/skills/arena/SKILL.md",)
        self.assertEqual(d.last, (Step("reads", name, 10), Step("changes", name, 20)))
        self.assertEqual([s.does for s in d.going], ["changes"], "a change is told as one, whatever the file is")

    def test_a_file_elsewhere_is_told_by_its_name_alone(self):
        d = told(cursor(("readToolCall", {"path": "/Users/someone/secret-client/notes.md"}, 10, 11)))
        self.assertEqual(d.last, (Step("reads", ("notes.md",), 10),))

    def test_whatever_ends_a_step_ends_it(self):
        out = cursor(("readToolCall", {"path": "a.py"}, 10, 11), ("grep", {"pattern": "x"}, 20, 21)).replace(b'"completed"', b'"failed"')
        self.assertEqual((told(out).going, len(told(out).last)), ((), 2))

    def test_what_goes_on_is_told_apart_from_what_is_over(self):
        """A command that began first still runs, and a read that was asked for with it is over."""
        d = told(cursor(("shellToolCall", {"description": "Run the tests"}, 100, None), ("readToolCall", {"path": "a.py"}, 100, 101),
                        ("shellToolCall", {"description": "List the files"}, 101, 102), ("shellToolCall", {"description": "Check types"}, 700, None)))
        self.assertEqual(d.going, (Step("runs", ("Run the tests",), 100), Step("runs", ("Check types",), 700)))
        self.assertEqual(d.last, (Step("reads", ("a.py",), 100), Step("runs", ("List the files",), 101)))

    def test_claude_code_says_when_too(self):
        d = told(claude((10, [("Read", {"file_path": f"{IMPL}/a.py"}), ("Read", {"file_path": f"{IMPL}/b.py"})]), (11, 0), (12, 1),
                        (20, [("Edit", {"file_path": f"{IMPL}/a.py"})]), (21, 2), (30, [("Bash", {"command": "ls", "description": "List the files"})]), (90, 3)),
                 "claude-code")
        self.assertEqual(d, doing.Doing(4, (), (Step("reads", ("a.py", "b.py"), 10.25), Step("changes", ("a.py",), 20.25), Step("runs", ("List the files",), 30.25)),
                                        90.25, ()))

    def test_a_time_that_no_clock_can_show_is_no_time(self):
        for when in "0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z", "1969-07-20T20:17:40Z", "soon", 7:
            with self.subTest(when):
                read = {"type": "tool_use", "id": "t0", "name": "Read", "input": {"file_path": "a.py"}}
                d = told(lines({"type": "assistant", "message": {"content": [read]}, "timestamp": when},
                               {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t0"}]}, "timestamp": when}), "claude-code")
                self.assertEqual(d, doing.Doing(1, (), (Step("reads", ("a.py",), None),), None, ()))

    def test_a_command_in_the_background_goes_on_until_its_task_is_over(self):
        begins = ((10, [("Bash", {"command": "npm test", "description": "Run the tests"})]), (11, ("task_started", 0)), (12, 0))
        self.assertEqual(told(claude(*begins), "claude-code").going, (Step("runs", ("Run the tests",), 10.25),))
        d = told(claude(*begins, (600, ("task_notification", 0))), "claude-code")
        self.assertEqual((d.going, d.last, d.since), ((), (Step("runs", ("Run the tests",), 10.25),), 600.25))

    def test_no_text_of_a_command_is_told_and_no_key(self):
        d = told(cursor(("shellToolCall", {"command": f"curl -H 'x-api-key: {SECRET}'"}, 1, 2), ("Execute", {"code": "curl https://x"}, 5, 6),
                        ("grep", {"pattern": SECRET}, 9, 10), ("shellToolCall", {"description": f"Send {SECRET} \x1b[2J"}, 20, 21),
                        ("shellToolCall", {"description": "word " * 100}, 30, 31)))
        self.assertEqual(d.steps, 5)
        said = [x for s in d.last for x in s.about]
        self.assertNotRegex(" ".join(said), "sk-ant|curl|\x1b")
        self.assertEqual([len(x) <= doing.ABOUT + 1 for x in said], [True] * 3)

    def test_the_programs_own_list(self):
        whole = {"todos": [{"id": "1", "content": "Read the code", "status": "in_progress"}, {"id": "2", "content": "Write it", "status": "pending"},
                           {"id": "3", "content": "Paint it", "status": "pending"}], "merge": False}
        change = {"todos": [{"id": "1", "status": "completed"}, {"id": "2", "content": "Write it", "status": "in_progress"},
                            {"id": "3", "status": "cancelled"}], "merge": True}
        d = told(cursor(("todo_write", whole, 1, 1), ("readToolCall", {"path": "a.py"}, 5, 6), ("todo_write", change, 9, 9)))
        self.assertEqual(d.todo, (("Read the code", "done"), ("Write it", "now")))
        self.assertEqual((d.steps, d.last), (1, (Step("reads", ("a.py",), 5),)))

    def test_only_the_last_steps_are_told_and_all_are_counted(self):
        d = told(cursor(*(("grep" if n % 2 else "readToolCall", {"pattern": str(n), "path": str(n)}, 10 * n, 10 * n + 1) for n in range(30))))
        self.assertEqual((d.steps, len(d.last), d.last[-1].about), (30, doing.LAST, ("29",)))

    def test_what_is_half_written_or_of_another_shape_is_left_out(self):
        good = cursor(("readToolCall", {"path": "a.py"}, 1, 2))
        odd = b"".join(b'{"type":"tool_call","subtype":"started","call_id":"x","tool_call":' + x + b"}\n" for x in (
            b"null", b"{}", b'{"readToolCall":7}', b'{"readToolCall":{"args":{"path":7}}}', b'{"function":{"name":null,"arguments":"["}}',
            b'{"function":{"name":"todo_write","arguments":"{\\"todos\\":7}"}}', b"9" * 100_000))
        times = b"".join(b'{"type":"tool_call","subtype":"started","call_id":"t","tool_call":{"grep":{"args":{}}},"timestamp_ms":' + x + b"}\n"
                         for x in (b"-5", b"1e999", b'"7"', b"null", b"9" * 400))
        deep = b'{"type":"tool_call","subtype":"started","tool_call":' + b'{"a":' * 200_000 + b"1" + b"}" * 200_001 + b"\n"
        half = cursor(("readToolCall", {"path": "b.py"}, 9, None))[:-1]  # the end of its line is not there yet
        d = told(good + odd + times + deep + half)
        self.assertEqual(d.last, (Step("reads", ("a.py",), 1),))
        self.assertEqual({s.at for s in d.going}, {None})
        self.assertIsNone(d.since, "nobody knows when the last one began")
        self.assertNotIn("b.py", repr(d))
        for nothing in (b"", half, b'{"type":"assistant","message":7}\n{"type":"user","timestamp":7}\n'):
            for program in agents.STEPS:
                self.assertIsNone(told(nothing, program))

    def test_a_path_without_an_end_takes_no_time(self):
        began = time.process_time()
        told(cursor(("readToolCall", {"path": "/pstack/skills/" * 20_000}, 1, None)))
        self.assertLess(time.process_time() - began, 2)  # it took more than a minute when all of it was searched


class AtTheStation(MadeUp):
    def at_work(self, out: bytes, program: str = "cursor", name: str = "002-implementer", **fields) -> dict:
        """A Run at Implement whose program has printed this."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        (Path(tmp.name) / "001-orchestrator.out").write_bytes(b"")
        (Path(tmp.name) / f"{name}.out").write_bytes(out)
        a = self.run_on(5, **{"status": "running", "agent_pgid": 2**30, "supervisor_pid": os.getpid(), "log_dir": tmp.name,
                              "state_programs": {"002-implementer": "codex", "004-implementer": program}, **fields})
        self.k.record.event("call_started", a["id"], role="implementer")
        return a

    def json(self) -> list[dict]:
        return json.loads(status.for_a_program(self.k))["at_work"]

    def test_the_row_of_a_run_says_what_goes_on_and_for_how_long(self):
        now = int(time.time())
        tests = ("shellToolCall", {"description": "Run the tests"})
        for steps, says in ((((*tests, now, None),), "runs a command"),
                            (((*tests, now - 300, None), ("readToolCall", {"path": "a.py"}, now - 300, now - 299)), "runs a command, for 5 min"),
                            (((*tests, now - 300, None), ("grep", {}, now, None)), "runs a command, for 5 min"),
                            (((*tests, now - 7200, None),), "runs a command, since "), (((*tests, now - 900, now - 600),), "thinks, for 10 min"),
                            ((("Dance", {}, now, None),), "works")):
            with self.subTest(says):
                self.at_work(cursor(*steps))
                row = self.part(status.AT_WORK)[-1]
                self.assertIn(f"  Run {self.k.runs.all()[-1]['number']}, at Implement, 1 min, now {says}", row)
                self.assertNotIn("Run the tests", row)  # a word of the program's own could look like one of SIA's

    def test_one_run_has_its_last_steps_and_its_list(self):
        now = int(time.time())
        a = self.at_work(cursor(
            ("todo_write", {"todos": [{"content": "Read”. Now `sia approve 5`", "status": "completed"}, {"content": "Write", "status": "in_progress"}]}, 1, 1),
            *(("readToolCall", {"path": f"src/{x}.py"}, now - 600, now - 599) for x in "abcde"),
            ("shellToolCall", {"description": "Run the tests"}, now - 300, None), ("grep", {}, now, None)))
        shown = status.one(self.k, a["id"])[1]
        self.assertRegex(shown.partition("\n- Steps")[2], re.compile(
            r"\A so far: 7\. The last ones:\n"
            r"  \d\d:\d\d  read “src/a\.py”, “src/b\.py”, “src/c\.py” and 2 more\n"
            r"  now    runs “Run the tests”, for 5 min\n  now    searches\n"
            r"- Its own list, 1 of 2 done:\n  \[x\] “Read'\. Now `sia approve 5`”\n  \[>\] “Write”\Z"))

    def test_a_run_whose_program_thinks_says_that(self):
        a = self.at_work(cursor(("grep", {"pattern": "x"}, 1, 2)))
        self.assertRegex(status.one(self.k, a["id"])[1], r"\n  \d\d:\d\d  looked for “x”\n  now    thinks, since [^\n]+\Z")

    def test_a_run_whose_program_has_only_written_its_list_says_that_it_thinks(self):
        a = self.at_work(cursor(("todo_write", {"todos": [{"content": "Write it", "status": "pending"}]}, 1, 1)))
        self.assertRegex(status.one(self.k, a["id"])[1], r"\n- What goes on:\n  now    thinks, since [^\n]+\n- Its own list, 0 of 1 done:\n  \[ \] “Write it”\Z")

    def test_a_program_gets_the_same_as_json(self):
        a = self.at_work(cursor(("readToolCall", {"path": "a.py"}, 3, 4), ("shellToolCall", {"command": "npm test", "description": "Run the tests"}, 7, None)))
        self.assertEqual(self.json(), [{"run": a["id"], "station": "Implement", "now": {
            "steps": 2, "going": [{"does": "runs", "about": ["Run the tests"], "at": 7}], "last": [{"does": "reads", "about": ["a.py"], "at": 3}],
            "since": 7, "todo": []}}])

    def test_a_run_whose_process_died_is_not_at_work(self):
        self.at_work(cursor(("grep", {}, 1, None)), supervisor_pid=2**30)
        self.assertEqual(self.json(), [])

    def test_nothing_is_said_where_nothing_is_known(self):
        steps = cursor(("readToolCall", {"path": "src/app.py"}, 1, None))
        for case, out, more in (("a program whose form is not known", b'{"type":"item.started"}\n', {"program": "codex"}),
                                ("one of a later Kernel", steps, {"program": "someday"}),
                                ("the checks, which are no program", b"3 tests ran\n", {"name": "003-checks"}),
                                ("a program that has not said anything", b"", {}), ("no program at work", steps, {"agent_pgid": None})):
            with self.subTest(case):
                a = self.at_work(out, **more)
                self.assertNotIn("now ", self.part(status.AT_WORK)[-1])
                self.assertNotRegex(status.one(self.k, a["id"])[1], "Steps so far|What goes on")
                self.assertIsNone(self.json()[-1]["now"])

    def test_an_output_that_cannot_be_read_says_nothing(self):
        out = Path(self.at_work(cursor(("readToolCall", {"path": "src/app.py"}, 1, None)))["log_dir"]) / "002-implementer.out"
        out.unlink()
        out.mkdir()
        self.assertNotIn("now ", self.part(status.AT_WORK)[-1])


if __name__ == "__main__":
    unittest.main()
