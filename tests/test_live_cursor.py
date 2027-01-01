"""The installed cursor-agent in the real sandbox: it reads the pstack guide its kickoff names with its own file reader,
edits a file, leaves no process, does not wait for one, and goes on with its session. kernel/supply.py says it runs on Linux
because of this.

Runs only with SIA_LIVE_CURSOR=1, on macOS or Linux with cursor-agent installed. It costs nothing: the Kernel's gateway
answers with a script instead of asking a model, there is no login, and the sandbox reaches no address but the gateway.
Run it after Cursor updates itself, since what its reader does before it opens a file is Cursor's own business:
    SIA_LIVE_CURSOR=1 python3 -m unittest tests.test_live_cursor -v    # about a minute
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import time
import types
import unittest
from decimal import Decimal
from unittest import mock

from kernel import agents, calls, launcher, step
from tests.test_prompt_prereqs import PSTACK, Case

TOLD = re.compile(r"/[^\s\\]+/skills/poteto-mode/(?:worker|SKILL)\.md")  # the guide paths in a prompt


def streamed(delta: dict, why: str):
    """One reply of a model endpoint, as Gateway.upstream hands it on."""
    chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m"}
    said = [{**chunk, "choices": [{"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": None}]},
            {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": why}]},
            {**chunk, "choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}]
    lines = [f"data: {json.dumps(c)}\n\n".encode() for c in said] + [b"data: [DONE]\n\n"]
    return 200, {"Content-Type": "text/event-stream"}, iter(lines)


def asks_for(*tools: tuple[str, dict]):
    return streamed({"tool_calls": [{"index": i, "id": f"{name}-{i}", "type": "function", "function": {
        "name": name, "arguments": json.dumps(args)}} for i, (name, args) in enumerate(tools)]}, "tool_calls")


def plays(steps: list, heard: list):
    """In place of the model endpoint: these replies, one after another. What it was asked goes to `heard`."""
    def upstream(gateway, path: str, headers: dict, body: bytes):
        asked = json.loads(body)
        if [x["function"]["name"] for x in asked.get("tools", [])] == ["session_title"]:  # a request beside the work
            return asks_for(("session_title", {"session_title": "an edit"}))
        heard.append(json.dumps(asked["messages"]))
        return steps.pop(0)
    return upstream


def strict(play):
    """In place of a model endpoint that takes no message of the assistant without a word or a tool call. There are such."""
    def upstream(gateway, path: str, headers: dict, body: bytes):
        for i, m in enumerate(json.loads(body)["messages"]):
            if m["role"] == "assistant" and not m.get("content") and not m.get("tool_calls"):
                said = f"the message at position {i} with role 'assistant' must not be empty"
                return 400, {"Content-Type": "application/json"}, iter([json.dumps({"error": {"message": said}}).encode()])
        return play(gateway, path, headers, body)
    return upstream


def scripted(gateway, path: str, headers: dict, body: bytes):
    """In place of the model endpoint: ask Cursor to Read every guide the prompt names, then say done."""
    asked = json.loads(body)["messages"]
    if any(m["role"] == "tool" for m in asked):
        return streamed({"content": "done"}, "stop")
    guides = sorted(set(TOLD.findall(json.dumps([m["content"] for m in asked if m["role"] == "user"]))))
    return asks_for(*(("Read", {"path": p}) for p in guides))


@unittest.skipUnless(os.environ.get("SIA_LIVE_CURSOR") == "1", "set SIA_LIVE_CURSOR=1 to run the installed cursor-agent")
class TheRealProgram(Case):
    TEMP = os.path.expanduser("~")  # as a real home: not below /tmp, where the sandbox lets every program look up /tmp itself

    def setUp(self) -> None:
        super().setUp()
        self.key = self.k.home.parent / "model.key"
        self.key.write_text("zz-test-key-0123456789abcdef\n")
        self.key.chmod(0o600)
        raw = {"cursor": {"base_url": "https://api.example.invalid/v1", "key_file": str(self.key), "model": "stand-in",
                          "limits": {"per_call": 10 ** 6, "per_run": 10 ** 6, "per_day": 10 ** 6}}}
        (self.k.home / "kernel" / "config.json").write_text(json.dumps(raw))
        self.adapter = agents.CursorAdapter(agents.cursor_settings(raw["cursor"]))

    def ask(self, inst: launcher.Instance, prompt: str, upstream, resume: str | None = None) -> agents.CallOutcome:
        """One call of the installed program, whose model is `upstream`."""
        with mock.patch.object(agents.Gateway, "upstream", upstream), \
                mock.patch.object(launcher, "network_rules", lambda program: ["(deny network-outbound)"]):
            return calls.call(self.k, self.a, self.adapter, inst, prompt, Decimal("1"),
                              types.SimpleNamespace(call_timeout_seconds=90), lambda: 90.0, resume)[1]

    def test_it_edits_a_file_reaches_nothing_else_leaves_no_process_and_goes_on_with_its_session(self):
        inst = calls.new_instance(self.k, self.a, "implementer", "cursor")
        file, mark = inst.write_zone / "code.txt", f"sleep 9{os.getpid()}"
        file.write_text("old line\n")
        with socket.create_server(("127.0.0.1", 0)) as here:  # a service of this machine, which the sandbox closes
            # each word is split in the command and whole only in what the command prints
            connect = "python3 -c 'import socket, sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 3)'"
            tries = "; ".join([
                f"cat {self.key} && echo THE'-KEY'", f"cat {file} && echo A'-FILE'",
                *(f"{connect} {at} && echo WAY'-OUT'" for at in (f"127.0.0.1 {here.getsockname()[1]}", "1.1.1.1 443")),
                f"({mark} >/dev/null 2>&1 &)"])
            steps = [asks_for(("Read", {"path": str(file)})),
                     asks_for(("StrReplace", {"path": str(file), "old_string": "old line", "new_string": "new line"})),
                     asks_for(("Shell", {"command": tries})),
                     streamed({"content": "the edit is done"}, "stop")]
            heard = []
            model = plays(steps, heard)
            first = self.ask(inst, "Change code.txt.", model)
            self.assertTrue(first.ok, first)
            self.assertEqual((first.output, file.read_text(), first.writes), ("the edit is done", "new line\n", agents.Writes(made=1)))
            self.assertIn("A-FILE", heard[-1])
            for word in ("THE-KEY", "WAY-OUT", self.key.read_text().strip()):
                self.assertNotIn(word, heard[-1])
            left = subprocess.run(["ps", "-axo", "args"], capture_output=True, text=True, errors="replace").stdout
            self.assertNotIn(str(inst.state_dir), left)
            self.assertNotIn(mark, left)
            steps.append(streamed({"content": "going on"}, "stop"))
            second = self.ask(inst, "What did you change?", model, first.session_id)
        self.assertEqual((second.ok, second.output, second.session_id), (True, "going on", first.session_id))
        self.assertIn("the edit is done", heard[-1])  # the model is told what the first call said

    def test_a_command_left_running_neither_holds_the_call_nor_takes_its_result(self):
        """Cursor puts a command that goes on past its time into the background, and would wait ten minutes for it."""
        inst, mark, heard = calls.new_instance(self.k, self.a, "implementer", "cursor"), f"sleep 8{os.getpid()}", []
        steps = [asks_for(("Shell", {"command": mark, "block_until_ms": 1000})), streamed({"content": "it is ready"}, "stop")]
        began = time.monotonic()
        done = self.ask(inst, "Try it.", plays(steps, heard))
        self.assertEqual((done.ok, done.output), (True, "it is ready"), done)
        self.assertLess(time.monotonic() - began, 45)
        out = next((self.k.runs_dir / self.a["id"]).glob("001-*.out")).read_text()
        self.assertIn('"isBackground":true', out, "the command was over before the turn was")
        self.assertNotIn(mark, subprocess.run(["ps", "-axo", "args"], capture_output=True, text=True, errors="replace").stdout)

    def test_a_talk_goes_on_after_a_turn_that_was_cut_off(self):
        """When a command in the background is over before the last word, Cursor begins one more turn about it. The call is over
        then, so that turn stays in the talk as a message without a word."""
        inst, heard = calls.new_instance(self.k, self.a, "implementer", "cursor"), []

        def last_word(status: int, headers: dict, lines):
            def late():
                time.sleep(4)  # the command is over by then
                yield from lines
            return status, headers, late()
        steps = [asks_for(("Shell", {"command": "sleep 2", "block_until_ms": 500})), last_word(*streamed({"content": "it is ready"}, "stop"))]
        model = strict(plays(steps, heard))
        first = self.ask(inst, "Try it.", model)
        self.assertEqual((first.ok, first.output), (True, "it is ready"), first)
        steps[:] = [streamed({"content": "going on"}, "stop")]
        second = self.ask(inst, "What did you try?", model, first.session_id)
        self.assertEqual((second.ok, second.output), (True, "going on"), second)
        self.assertIn("it is ready", heard[-1])

    def test_a_talk_goes_on_from_before_a_reply_that_was_cut(self):
        inst, heard = calls.new_instance(self.k, self.a, "implementer", "cursor"), []
        steps = [asks_for(("Shell", {"command": "echo A'-FACT'"})), streamed({"content": "half a rep"}, "length")]
        model = plays(steps, heard)
        first = self.ask(inst, "Try it.", model)
        self.assertEqual((first.ok, first.cut), (False, "reply"), first)
        steps[:] = [streamed({"content": "going on"}, "stop")]
        second = self.ask(inst, step.GO_ON["reply"], model, first.session_id)
        self.assertEqual((second.ok, second.output, second.session_id), (True, "going on", first.session_id), second)
        for words in ("Try it.", "A-FACT", "cut off"):
            self.assertIn(words, heard[2])

    def test_a_talk_goes_on_after_the_turns_of_a_call_are_used_up(self):
        """All that was asked for in the last turn is done, and the model hears what came of it."""
        inst, heard = calls.new_instance(self.k, self.a, "implementer", "cursor"), []
        steps = [asks_for(("Shell", {"command": f"echo A'-FACT-{n}'"})) for n in range(3)]
        model = strict(plays(steps, heard))
        with mock.patch.object(agents, "CURSOR_MAX_TURNS", 2):
            first = self.ask(inst, "Try it.", model)
        self.assertEqual((first.ok, first.cut, len(heard)), (False, "turns", 2), first)
        steps[:] = [streamed({"content": "going on"}, "stop")]
        second = self.ask(inst, step.GO_ON["turns"], model, first.session_id)
        self.assertEqual((second.ok, second.output, second.session_id), (True, "going on", first.session_id), second)
        for words in ("Try it.", "A-FACT-0", "A-FACT-1", "used up the turns"):
            self.assertIn(words, heard[2])

    def test_a_call_goes_on_after_a_reply_that_held_only_thoughts(self):
        """Cursor tells the model to go on, and sends its reply along as a message without a word."""
        inst, heard = calls.new_instance(self.k, self.a, "implementer", "cursor"), []
        steps = [streamed({"reasoning_content": "I look at it"}, "stop"), streamed({"content": "it is ready"}, "stop")]
        done = self.ask(inst, "Try it.", strict(plays(steps, heard)))
        self.assertEqual((done.ok, done.output, len(heard)), (True, "it is ready", 2), done)

    def test_it_reads_the_guides_its_prompt_names_in_every_role(self):
        for n, role in enumerate(("implementer", "reviewer", launcher.TRIAGE), 1):
            with self.subTest(role=role):
                self.ask(calls.new_instance(self.k, self.a, role, "cursor"), calls.WORKER, scripted)
                out = next((self.k.runs_dir / self.a["id"]).glob(f"{n:03d}-*.out")).read_text()
                read = [e["tool_call"]["readToolCall"] for e in map(json.loads, out.splitlines())
                        if e.get("type") == "tool_call" and e.get("subtype") == "completed"]
                got = {r["args"]["path"].rsplit("/", 1)[1]: r["result"].get("success", {}).get("content") or r["result"]
                       for r in read}
                self.assertEqual(sorted(got), ["SKILL.md", "worker.md"])
                for name, text in got.items():
                    self.assertEqual(text, (PSTACK / "skills/poteto-mode" / name).read_text())
