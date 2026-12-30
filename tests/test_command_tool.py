"""The tool for commands that Antigravity gets in place of its own (kernel/command_tool.py, ADR-0053): it is started as that program
starts it, and asked over its standard input as the Model Context Protocol says. No sandbox here: tests/test_antigravity.py has it.
"""

import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import command_tool

TOOL = Path(command_tool.__file__)


class Tool(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(os.path.realpath(tmp.name))
        (self.d / "work" / "src").mkdir(parents=True)
        (self.d / "tmp").mkdir()
        self.server = subprocess.Popen(
            [sys.executable, "-I", str(TOOL), "GEMINI_API_KEY"], cwd=self.d / "work", text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env={"PATH": os.environ["PATH"], "TMPDIR": str(self.d / "tmp"), "GEMINI_API_KEY": "not-a-key", "KEPT": "yes"})
        self.addCleanup(self.close)
        self.asked = 0

    def close(self):
        self.server.stdin.close()
        self.server.stdout.close()
        self.server.wait(20)

    def send(self, method, params=None, number=None):
        self.server.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {}),
                                            **({"id": number} if number is not None else {})}) + "\n")
        self.server.stdin.flush()

    def heard(self) -> dict:
        return json.loads(self.server.stdout.readline())

    def ask(self, method, params=None) -> dict:
        self.asked += 1
        self.send(method, params, self.asked)
        answer = self.heard()
        self.assertEqual(answer["id"], self.asked)
        return answer

    def run_(self, command, **more) -> tuple[str, bool]:
        said = self.ask("tools/call", {"name": "run", "arguments": {"command": command, "description": "a test", **more}})["result"]
        ((kind, text),) = [(x["type"], x["text"]) for x in said["content"]]
        self.assertEqual(kind, "text")
        return text, said["isError"]

    def test_it_introduces_itself_and_its_one_tool(self):
        said = self.ask("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "a", "version": "1"}})
        self.assertEqual((said["result"]["protocolVersion"], said["result"]["capabilities"]), ("2025-11-25", {"tools": {}}))
        self.send("notifications/initialized")
        self.assertEqual(self.ask("ping")["result"], {})
        (tool,) = self.ask("tools/list")["result"]["tools"]
        self.assertEqual((tool["name"], tool["inputSchema"]["required"]), ("run", ["command", "description"]))
        self.assertEqual(set(tool["inputSchema"]["properties"]), {"command", "description", "folder", "timeout_seconds"})

    def test_what_is_no_question_gets_no_answer_and_what_it_does_not_know_a_no(self):
        for line in ("no JSON", "[]", "3", '{"id": 7, "result": {}}', '{"method": "notifications/roots/list_changed"}', '{"id": [7], "method": "ping"}',
                     *(f'{{"method": "notifications/cancelled", "params": {{"requestId": {x}}}}}' for x in ("7", "[7]", "null"))):
            self.server.stdin.write(line + "\n")
        self.assertEqual(self.ask("resources/list")["error"]["code"], -32601)
        self.assertEqual(self.ask("tools/call", {"name": "rm", "arguments": {}})["error"]["message"], "There is no rm here.")

    def test_a_command_runs_in_the_work_folder_without_a_terminal_and_without_the_programs_key(self):
        text, failed = self.run_("pwd; echo to the other >&2; tty; cat; echo \"[${GEMINI_API_KEY-none}] $KEPT\"")
        self.assertEqual((text.split("\n[exit")[0], failed), (f"{self.d / 'work'}\nto the other\nnot a tty\n[none] yes\n", False))
        self.assertRegex(text, r"\n\n\[exit code 0, \d+\.\d s\]$")
        for folder in ("src", str(self.d / "work" / "src")):
            self.assertIn(f"{self.d / 'work' / 'src'}\n", self.run_("pwd", folder=folder)[0])

    def test_how_it_ended_is_said(self):
        for command, words in (("exit 3", "[it printed nothing]\n[exit code 3, "), ("echo no; false", "no\n\n[exit code 1, "),
                               ("kill -9 $$", "[it printed nothing]\n[ended by signal 9, ")):
            text, failed = self.run_(command)
            self.assertTrue(text.startswith(words), text)
            self.assertFalse(failed, "it ran, so it is an answer")

    def test_what_cannot_run_is_said_so(self):
        for given, words in (({"command": " "}, "command must be"), ({"command": 3}, "command must be"),
                             ({"command": "ls", "folder": "none"}, "There is no folder none."),
                             ({"command": "ls", "folder": 3}, "There is no folder 3."), ({"command": "echo a\0b"}, "null byte")):
            said = self.ask("tools/call", {"name": "run", "arguments": given})["result"]
            self.assertTrue(said["isError"])
            self.assertIn(words, said["content"][0]["text"])
        self.assertTrue(self.ask("tools/call", {"name": "run", "arguments": None})["result"]["isError"])

    def test_of_a_long_output_it_shows_both_ends_and_names_the_file_with_all_of_it(self):
        text, _ = self.run_("seq 1 20000")
        self.assertLess(len(text), command_tool.HEAD + command_tool.TAIL + 400)
        self.assertTrue(text.startswith("1\n2\n3\n"))
        self.assertIn("\n19999\n20000\n\n[exit code 0, ", text)
        left, file = text.split("\n\n[")[1].split("]")[0].split(" bytes are left out here. All of it is in ")
        everything = "".join(f"{i}\n" for i in range(1, 20001))
        self.assertEqual(Path(file).read_text(), everything)
        head, tail = text.split(f"\n\n[{left} bytes")[0] + "\n", text.split(f"{file}]\n\n")[1].split("\n[exit")[0]
        self.assertEqual((everything.startswith(head), everything.endswith(tail), len(head) + len(tail) + int(left)), (True, True, len(everything)))
        self.assertIn("bytes are left out", self.run_("head -c 20000 /dev/zero | tr '\\0' x")[0], "one line without an end")

    def test_a_command_that_prints_without_end_is_stopped_and_does_not_fill_the_disk(self):
        with mock.patch.object(command_tool, "MOST_BYTES", 2 ** 20), mock.patch.object(tempfile, "tempdir", str(self.d / "tmp")):
            text = command_tool.Server(io.StringIO()).run(1, {"command": "while :; do head -c 100000 /dev/zero | tr '\\0' x; done"})
        self.assertRegex(text, r"\n\n\[stopped, because it printed more than 1 MB, \d\.\d s\]$")
        (file,) = (self.d / "tmp").iterdir()
        self.assertEqual(file.stat().st_size, 2 ** 20)

    def test_a_command_may_clear_the_folder_with_its_own_output_away(self):
        text, failed = self.run_('echo before; rm -r "$TMPDIR"; echo after')
        self.assertEqual((text.split("\n\n[exit")[0], failed), ("before\nafter", False), "it ran, so nobody shall run it again")
        self.assertIn("the next\n", self.run_("echo the next")[0])

    def test_a_command_that_takes_too_long_is_ended_with_all_that_it_started(self):
        began = time.monotonic()
        text, failed = self.run_("echo begun; sleep 60 & echo $! > child; sleep 60", timeout_seconds=1)
        self.assertLess(time.monotonic() - began, 15)
        self.assertRegex(text, r"^begun\n\n\[stopped, because it was not done in 1 seconds\. timeout_seconds gives it up to 7200, ")
        self.assertFalse(failed)
        self.gone(int((self.d / "work" / "child").read_text()))

    def gone(self, pid: int) -> None:
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.1)
        os.kill(pid, signal.SIGKILL)
        self.fail("it still runs")

    def test_what_a_command_leaves_running_holds_nothing_up(self):
        began = time.monotonic()
        text, _ = self.run_("(sleep 3; echo late) & echo $!; echo at once")
        self.assertLess(time.monotonic() - began, 2.5)
        self.assertRegex(text, r"^\d+\nat once\n\n\[exit code 0, ")

    def test_two_at_a_time_and_one_of_them_called_off(self):
        self.send("tools/call", {"name": "run", "arguments": {"command": "echo $$ > slow; sleep 60"}}, "slow")
        self.send("tools/call", {"name": "run", "arguments": {"command": "echo quick"}}, "quick")
        quick = self.heard()
        self.assertEqual((quick["id"], quick["result"]["content"][0]["text"][:5]), ("quick", "quick"))
        while not (self.d / "work" / "slow").exists() or not (self.d / "work" / "slow").read_text():
            time.sleep(0.05)
        self.send("notifications/cancelled", {"requestId": "slow", "reason": "no longer needed"})
        self.assertIn("ended by signal 15", self.heard()["result"]["content"][0]["text"])
        self.gone(int((self.d / "work" / "slow").read_text()))

    def test_one_that_is_called_off_at_once_does_not_go_on_either(self):
        began = time.monotonic()
        for number in range(5):
            self.send("tools/call", {"name": "run", "arguments": {"command": "sleep 20; touch made"}}, number)
            self.send("notifications/cancelled", {"requestId": number})
        for _ in range(5):
            self.assertIn("ended by signal 15", self.heard()["result"]["content"][0]["text"])
        self.assertLess(time.monotonic() - began, 10)
        self.assertFalse((self.d / "work" / "made").exists())

    def test_when_the_program_is_done_no_command_goes_on(self):
        for how in ("its input ends", "it is told to end"):
            with self.subTest(how=how):
                server = subprocess.Popen([sys.executable, "-I", str(TOOL)], cwd=self.d / "work", text=True, stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, env={"PATH": os.environ["PATH"], "TMPDIR": str(self.d / "tmp")})
                with server:
                    server.stdin.write('{"id": 1, "method": "tools/call", "params": {"name": "run", "arguments": {"command": "echo $$ > pid; sleep 60"}}}\n')
                    server.stdin.flush()
                    pid = self.d / "work" / "pid"
                    while not pid.exists() or not pid.read_text().strip():
                        time.sleep(0.05)
                    if how == "its input ends":
                        server.stdin.close()
                    else:
                        server.terminate()
                    self.gone(int(pid.read_text()))
                    self.assertEqual(server.wait(10), 0)
                    pid.unlink()


if __name__ == "__main__":
    unittest.main()
