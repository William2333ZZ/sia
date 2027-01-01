"""Google's Antigravity (agy) as an agent program (ADR-0053): how it is started, what its output comes to, and whole calls of it in
the real sandbox, where its commands run by SIA's own tool and its model is behind the Kernel's gateway.

InTheSandbox starts the stand-in of tests/model_service.py, which does what version 1.6.6 was seen to do. The program itself does the
same tests with SIA_LIVE_ANTIGRAVITY=1 (or the path of its file in place of 1). That costs nothing: no login, a key that is none, and
a script in place of the model. Run it with each new version of the program:
    SIA_LIVE_ANTIGRAVITY=1 python3 -m unittest tests.test_antigravity.TheRealProgram -v
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, calls, doing, gemini, launcher, limits, supply
from tests import model_service
from tests.test_prompt_prereqs import PSTACK, Case

LIVE = os.environ.get("SIA_LIVE_ANTIGRAVITY", "")
LINUX = sys.platform.startswith("linux")
TALK = "5f0c8a52-7b1e-4c7d-9a3e-2f6b1d4e8c90"  # its names for conversations are UUIDs
KEY = "zz-test-key-0123456789abcdef"
SECTION = {"base_url": "https://generativelanguage.googleapis.com", "key_file": "/opt/sia/gemini.key", "model": "gemini-4-hydrogen",
           "limits": {"per_call": 10 ** 6, "per_run": 10 ** 6, "per_day": 10 ** 6}}


def line(event: str, **said) -> str:
    return json.dumps({"event": event, **said}, separators=(",", ":"))


def tool(name: str, state: str = "DONE", index: int = 1, **given) -> str:
    return line("step_update", step_update={"conversation_id": TALK, "step_index": index, "state": state, "step_type": "tool", "tool_name": name,
                                            "tool_info": {"name": name, "parameters": given, "output": "x"}})


BEGUN = line("init", conversation_id=TALK, init={"cwd": "/w", "tools": ["read_file"], "permission_mode": "always-proceed"})


def ended(**said) -> str:
    return line("result", result={"conversation_id": TALK, "status": "SUCCESS", "response": "ready\n", "num_turns": 1,
                                  "usage": {"input_tokens": 9, "output_tokens": 4, "total_tokens": 13}, **said})


class ItsOutput(unittest.TestCase):
    def test_a_call_went_through_when_the_result_says_so_and_the_program_too(self):
        out = agents.antigravity_outcome("\n".join([BEGUN, "no JSON", "[1]", tool("read_file", Path="/w/a"), ended(), ""]), 0)
        self.assertEqual((out.ok, out.output, out.session_id, out.session_total_usd, out.tokens, out.stop), (True, "ready\n", TALK, None, None, None))
        self.assertEqual(agents.can_go_on(out.session_id, "reply"), "reply")
        for lines, code in (((BEGUN, ended()), 1), ((BEGUN, ended(status="ERROR", error="it broke")), 0), ((BEGUN, ended(status="CANCELED")), 0),
                            ((BEGUN, ended(finished_reason="error")), 0), ((BEGUN, ended(finished_reason="print_timeout")), 0),
                            ((BEGUN,), 0), ((), 0)):
            self.assertFalse(agents.antigravity_outcome("\n".join(lines), code).ok, lines)

    def test_the_last_words_are_those_of_the_last_step_that_has_any(self):
        def says(index: int, text: str, state: str = "DONE") -> str:
            return line("step_update", step_update={"conversation_id": TALK, "step_index": index, "step_type": "agent_response", "state": state,
                                                    "text_delta": text})
        for steps, words in (((says(1, "I look.\n"), tool("read_file", index=2, Path="/w/a"), says(3, '{"done": ', "ACTIVE"),
                               says(3, "true}\n")), '{"done": true}\n'),
                             ((says(1, "whole\n"), says(2, "ha", "ACTIVE"), says(2, "", "ERROR"), says(3, "")), "whole\n"), ((says(1, ""),), "ready\n")):
            self.assertEqual(agents.antigravity_outcome("\n".join([BEGUN, *steps, ended()]), 0).output, words)

    def test_what_it_says_of_a_failure_is_kept_and_stops_nothing(self):
        report = 'AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED (code 429): quota.","status":"RESOURCE_EXHAUSTED","error_code":429,"retryable":true}'
        for stdout, stderr, session, words in (
                (f"{BEGUN}\n{ended(status='ERROR', error='it broke.')}", "", TALK, "Antigravity said: it broke."),
                (BEGUN, f"warning: something\n{report}\n", TALK, "Antigravity said: RESOURCE_EXHAUSTED (code 429): quota."),
                (BEGUN, "AGY_ERROR: no JSON\n", TALK, "Antigravity gave no result (it exited with code 3)."),
                (BEGUN, "", TALK, "Antigravity gave no result (it exited with code 3)."),
                ("", "", "", "Antigravity gave no result (it exited with code 3)."),
                (ended(conversation_id="", status="ERROR", response="", error="no settings.\nat line 3"), "", "", "Antigravity did not start: no settings."),
                ("", "error: no settings\nat line 3\n", "", "Antigravity did not start: error: no settings.")):
            with self.subTest(words):
                out = agents.antigravity_outcome(stdout, 3, stderr)
                self.assertEqual((out.ok, out.output, out.session_id, out.stop, out.error, out.cut), (False, words, session, None, "", ""))
                self.assertIn("process log", out.fix)
                self.assertEqual(out.own_cause, "did not start" in words)

    def test_a_reply_that_grew_too_long_can_go_on_where_its_session_is_known(self):
        said = "A response attempt was discarded because its combined reasoning and output exceeded the output token limit\nOutput retries exhausted"
        for talk, goes_on in ((TALK, "reply"), ("no name for a conversation", "")):
            out = agents.antigravity_outcome(ended(conversation_id=talk, status="ERROR", response="", error=said), 3)
            self.assertEqual((out.cut, out.own_cause, out.fix), (goes_on, True, agents.CUT_FIX))
            self.assertIn("cut off", out.output)

    def test_a_port_that_was_taken_is_said_with_its_name(self):
        taken = "Traceback\nOSError: [Errno 48] Address already in use (while attempting to bind on address ('127.0.0.1', 23456))\n"
        out = agents.antigravity_outcome("", 1, taken)
        self.assertRegex(out.output, r"^Antigravity did not start: port 23456, ")
        self.assertEqual((out.own_cause, "another port" in out.fix), (True, True))

    def test_its_steps_are_told_by_what_they_are_for(self):
        said = [BEGUN, tool("read_file", "ACTIVE", 1, Path="/x/work/a-0007/impl/src/a.py"), tool("read_file", "DONE", 1, Path="/x/work/a-0007/impl/src/a.py"),
                tool("edit_file", "DONE", 2, Path="/x/work/a-0007/impl/src/a.py", Target="old", Replacement="new"),
                tool("mcp_sia_run", "ACTIVE", 3, command="echo a secret", description="Run the tests"), '{"event":"step_update","step_upd']
        now = doing.told(agents.STEPS["antigravity"]("\n".join(said).encode()), "a-0007")
        self.assertEqual((now.steps, [(s.does, s.about) for s in now.last], [(s.does, s.about) for s in now.going]),
                         (3, [(doing.READS, ("src/a.py",)), (doing.CHANGES, ("src/a.py",))], [(doing.RUNS, ("Run the tests",))]))
        self.assertIsNone(doing.told(agents.STEPS["antigravity"](f"{BEGUN}\n".encode()), "a-0007"))


class TheConfig(unittest.TestCase):
    def test_the_section_at_the_top_of_the_config_reaches_the_team(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            f.write_text(json.dumps({"limits": {"per_attempt_usd": 1, "per_attempt_minutes": 1}, "antigravity": SECTION,
                                     "agent": {"slots": [{"implementer": "antigravity", "reviewer": "antigravity"}]}}))
            team = agents.from_config(limits.load(f).agent)
        self.assertEqual((team.programs, type(team.adapters["antigravity"])), ({"antigravity"}, agents.AntigravityAdapter))
        self.assertEqual(team.adapters["antigravity"].settings.model, "gemini-4-hydrogen")

    def test_what_is_missing_or_wrong_is_said_with_the_name_of_its_section(self):
        for raw in (None, {}, {**SECTION, "base_url": "http://plain.invalid"}, {**SECTION, "key_file": "gemini.key"}, {**SECTION, "limits": {}},
                    {**SECTION, "model": "models/gemini-4-neon"}, {**SECTION, "model": "a b"}, {**SECTION, "models": {"nobody": "gemini-4-neon"}}):
            with self.subTest(raw=raw), self.assertRaises(limits.ConfigError) as e:
                agents.from_config({"adapter": "antigravity", "antigravity": raw})
            self.assertIn("antigravity", str(e.exception))

    def test_an_unknown_program_is_told_every_name_that_would_do(self):
        with self.assertRaises(limits.ConfigError) as e:
            agents.from_config({"adapter": "agy"})
        for name in supply.PROGRAMS:
            self.assertIn(f'"{name}"', str(e.exception))


class Starting(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(os.path.realpath(tmp.name))
        (self.d / "ws" / "impl").mkdir(parents=True)
        self.program = self.d / "agy"
        self.program.write_bytes(b"\xcf\xfa\xed\xfe" + b"\0" * 60)  # a native program, which the sandbox may read anywhere
        self.program.chmod(0o755)
        launcher.use_tools({"antigravity": str(self.program)})
        self.addCleanup(launcher.use_tools, {})
        self.inst = launcher.Instance("implementer", self.d / "ws", self.d / "state", "antigravity", keychain=False)
        self.adapter = agents.AntigravityAdapter(agents.antigravity_settings({**SECTION, "models": {"reviewer": "gemini-4-neon-high"}}))
        self.addCleanup(launcher.use_network, launcher.Network(said=False))

    def launch(self, prompt: str = "do it", resume: str | None = None) -> launcher.Launch:
        return self.adapter.launch(self.inst, prompt, Decimal("1"), resume)

    def test_the_command_line_and_the_environment(self):
        launch = self.launch()
        port = str(launcher.cursor_port(self.inst.state_dir))
        nowhere = () if LINUX else ("/usr/bin/env", "HTTPS_PROXY=http://127.0.0.1:1", "HTTP_PROXY=http://127.0.0.1:1")
        self.assertEqual(launch.argv, (
            launcher.python(), "-I", "-c", agents.EGRESS_BOOT, str(self.inst.state_dir / launcher.GATEWAY_SOCKET), port, *nowhere,
            str(self.program), "--input-format", "stream-json", "--output-format", "stream-json", "--model", "gemini-4-hydrogen",
            "--dangerously-skip-permissions", "--disable-slash-commands"))
        self.assertEqual(dict(launch.env), {"GEMINI_API_KEY": "not-a-key", "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{port}",
                                            "AGY_CLI_DISABLE_AUTO_UPDATE": "true"})
        self.assertEqual((launch.relay, launch.port, launch.secret, launch.keep), (True, int(port), "", ()))
        self.assertLessEqual(dict(launch.env).items(), launcher.build_env(self.inst, launch).items())
        self.inst = launcher.Instance("reviewer", self.d / "ws", self.d / "state-2", "antigravity", keychain=False)
        self.assertEqual(self.launch().argv[self.launch().argv.index("--model") + 1], "gemini-4-neon-high")

    def test_the_prompt_is_one_line_of_json_with_a_note_in_front_of_a_new_session(self):
        body = 'Order #7: say "hello" \u2028 {"x": 1}\nand C:\\n'
        said = self.launch(body).stdin
        self.assertEqual((said.count("\n"), said[-1]), (1, "\n"))
        asked = json.loads(said)
        self.assertEqual((asked["event"], list(asked["message"])), ("user", ["content"]))
        note, _, rest = asked["message"]["content"].partition("\n\n")
        self.assertEqual(rest, body)
        self.assertIn(f"{self.inst.home}/.gemini/config/plugins/pstack/skills/poteto-mode/SKILL.md", note)
        self.assertIn("mcp_sia_run", note)
        self.assertEqual(json.loads(self.launch("and now this", TALK).stdin)["message"]["content"], "and now this")
        self.assertEqual(json.loads(self.adapter.typed("ok?"))["message"]["content"], "ok?")

    def test_a_prompt_that_it_would_cut_is_not_handed_in(self):
        for size, resume in ((agents.ANTIGRAVITY_LONGEST, TALK), (agents.ANTIGRAVITY_LONGEST - 2000, None)):
            words = "\u5de5 " * (size // 4)  # four bytes each
            self.assertIn(words, self.launch(words, resume).stdin)
            with self.assertRaisesRegex(limits.ConfigError, r"too long \(19\d{4} bytes, at most 190000\)"):
                self.launch(words + "\u5de5 " * 525, resume)

    def test_the_home_it_gets(self):
        launch = self.launch()
        launcher.prepare_state(self.inst, launch=launch)
        home = self.inst.home
        settings = json.loads((home / ".gemini/antigravity-cli/settings.json").read_text())
        self.assertEqual((settings["modelProvider"], settings["permissions"], settings["notifications"]), ("gemini", {"deny": ["command(*)"]}, False))
        (name, server), = json.loads((home / ".gemini/config/mcp_config.json").read_text())["mcpServers"].items()
        self.assertEqual((name, server["cwd"], server["tools"]), ("sia", str(self.inst.write_zone), {"run": {"eager": True, "background": "off"}}))
        tool = Path(server["args"][1])
        self.assertEqual((tool.parent.parent, tool.read_text()), (home, (Path(agents.__file__).parent / "command_tool.py").read_text()))
        self.assertEqual(server["args"][2:5], [name for name, _ in launch.env], "the commands do not get what is the program's own")
        plugin = home / ".gemini/config/plugins/pstack"
        self.assertEqual(json.loads((plugin / "plugin.json").read_text())["name"], "pstack")
        self.assertEqual((plugin / "skills/poteto-mode/SKILL.md").read_text(), (PSTACK / "skills/poteto-mode/SKILL.md").read_text())
        self.assertTrue(os.access(plugin / "skills/show-me-your-work/scripts/log.sh", os.X_OK))

    def test_a_model_that_it_does_not_know_is_not_there(self):
        said = ('invalid model selection (--model "x" --effort ""): model x is not recognized as a known model or custom model in settings\n'
                "Available models:\n  Gemini 4 Neon (High)\n  Gemini 4 Neon (Low)\n  Gemini 3.1 Pro (High)\n")
        never = ended(conversation_id="", status="ERROR", response="", error=said)
        out = self.adapter.outcome(self.inst, never, 1, f"error: {said}AGY_ERROR: {{}}\n")
        self.assertEqual((out.ok, out.output), (False, "Antigravity does not know the model gemini-4-hydrogen, only gemini-4-neon, "
                                                       "gemini-3.1-pro. After `agy update` it may know more"))
        self.assertEqual((out.stop.program, out.stop.role, out.stop.model, out.stop.base_url),
                         ("antigravity", "implementer", "gemini-4-hydrogen", SECTION["base_url"]))
        self.assertIn("antigravity.model", out.stop.fix)
        begun = self.adapter.outcome(self.inst, f"{BEGUN}\n{ended(status='ERROR', error=said)}", 1, f"error: {said}")
        self.assertIsNone(begun.stop, "it works with its model already, and these are other words")

    @unittest.skipIf(LINUX, "the Linux sandbox has no network")
    def test_only_its_commands_get_the_way_out(self):
        proxy = "http://127.0.0.1:7899"
        for setting, given in (({"proxy": proxy}, {"HTTPS_PROXY": proxy, "HTTP_PROXY": proxy}), ({"proxy": None}, {})):
            launcher.use_network(launcher.checked_network(setting))
            launcher.prepare_state(self.inst, launch=self.launch())
            server = json.loads((self.inst.home / ".gemini/config/mcp_config.json").read_text())["mcpServers"]["sia"]
            self.assertEqual((server["env"], server["args"][5:]), (given, [] if given else ["HTTPS_PROXY", "HTTP_PROXY"]), setting)

    def test_a_resumed_session_keeps_its_own_talk_alone(self):
        other = TALK.replace("5", "6")
        launcher.prepare_state(self.inst)
        base = self.inst.home / ".gemini/antigravity-cli"
        for f in (f"conversations/{TALK}.db", f"conversations/{TALK}.db-wal", f"brain/{TALK}/notes.md", f"conversations/{other}.db",
                  f"brain/{other}/notes.md", "skills/mine/SKILL.md", "hooks.json", "settings.json"):
            (base / f).parent.mkdir(parents=True, exist_ok=True)
            (base / f).write_text("x")
        self.assertEqual(sorted(agents.conversations("antigravity", self.inst.home)),
                         [".gemini/antigravity-cli/brain", ".gemini/antigravity-cli/conversations"])
        launch = self.launch("go on", TALK)
        self.assertEqual(launch.argv[-2:], ("--conversation", TALK))
        launcher.prepare_state(self.inst, launch=launch)
        self.assertEqual(sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()),
                         [f"brain/{TALK}/notes.md", f"conversations/{TALK}.db", f"conversations/{TALK}.db-wal", "settings.json"])
        with self.assertRaises(ValueError):
            self.launch("x", "ses_short")

    def test_a_link_in_the_way_keeps_nothing(self):
        launcher.prepare_state(self.inst)
        (self.d / "outside").mkdir()
        (self.d / "outside" / f"{TALK}.db").write_text("x")
        (self.inst.home / ".gemini/antigravity-cli").mkdir(parents=True)
        (self.inst.home / ".gemini/antigravity-cli/conversations").symlink_to(self.d / "outside")
        self.assertEqual(self.launch("go on", TALK).keep, ())


def answers(*parts: dict, why: str = "STOP"):
    """One reply of Google's service, as Gateway.upstream hands it on."""
    said = {"candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": why, "index": 0}], "modelVersion": "gemini-4-hydrogen",
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2, "totalTokenCount": 12}}
    return 200, {"Content-Type": "text/event-stream"}, iter([f"data: {json.dumps(said)}\r\n\r\n".encode()])


def refuses(code: int, status: str, message: str, *details: dict):
    said = {"error": {"code": code, "message": message, "status": status, "details": list(details)}}
    return code, {"Content-Type": "application/json"}, iter([json.dumps(said).encode()])


def uses(name: str, **args) -> dict:
    return {"functionCall": {"name": name, "args": args}}


def runs(command: str):
    return answers(uses("mcp_sia_run", command=command, description="Look around", toolSummary="Look around"))  # agy itself asks for the last


class InTheSandbox(Case):
    TEMP = os.path.expanduser("~")  # as a real home: not below /tmp, where the sandbox lets every program look up /tmp itself

    def setUp(self) -> None:
        super().setUp()
        self.d = self.k.home.parent
        self.key = self.d / "model.key"
        self.key.write_text(KEY + "\n")
        self.key.chmod(0o600)
        (self.k.home / "kernel" / "config.json").write_text(json.dumps({"antigravity": {**SECTION, "key_file": str(self.key)}}))
        self.works_with("gemini-4-hydrogen")
        launcher.use_tools({"antigravity": self.program()})
        self.addCleanup(launcher.use_tools, {})
        self.steps, self.heard, self.rules = [], [], ["(deny network-outbound)"]

    def works_with(self, model: str) -> None:
        self.adapter = agents.AntigravityAdapter(agents.antigravity_settings({**SECTION, "key_file": str(self.key), "model": model}))

    def program(self) -> str:
        return str(model_service.install(self.d, "antigravity"))

    def upstream(self, gateway, path: str, headers: dict, body: bytes):
        """In place of Google's service: these replies, one after another; a function makes one of what was asked. That goes to heard."""
        self.assertEqual(headers.get("x-goog-api-key"), KEY)
        if "gemini-4-hydrogen:streamGenerateContent" not in path:  # a request beside the work, such as one for a title
            return answers({"text": "a title"})
        self.heard.append(json.dumps(json.loads(body)["contents"]))
        reply = self.steps.pop(0) if self.steps else answers({"text": "nothing more"})
        return reply(self.heard[-1]) if callable(reply) else reply

    def ask(self, inst: launcher.Instance, prompt: str, *steps, resume: str | None = None) -> tuple[str, agents.CallOutcome]:
        """One call of the program, whose model answers so."""
        self.steps[:] = steps
        with mock.patch.object(agents.Gateway, "upstream", lambda *a: self.upstream(*a)), \
                mock.patch.object(launcher, "network_rules", lambda program: self.rules):
            return calls.call(self.k, self.a, self.adapter, inst, prompt, Decimal("1"), types.SimpleNamespace(call_timeout_seconds=90),
                              lambda: 90.0, resume)

    def new(self) -> launcher.Instance:
        return calls.new_instance(self.k, self.a, "implementer", "antigravity")

    def output(self) -> bytes:
        return max((self.k.runs_dir / self.a["id"]).glob("*.out")).read_bytes()

    def test_its_commands_run_by_sias_tool_in_the_sandbox_and_it_goes_on_with_its_session(self):
        inst, mark = self.new(), f"sleep 9{os.getpid()}"
        file = inst.write_zone / "code.txt"
        file.write_text("old line\n")
        with socket.create_server(("127.0.0.1", 0)) as here:  # a service of this machine, which the sandbox closes
            # each word is split in the command and whole only in what the command prints
            connect = "python3 -c 'import socket, sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 3)'"
            tries = "; ".join([
                "pwd", "tty", f"cat {self.key} && echo THE'-KEY'", "cat code.txt && echo A'-FILE'", 'echo "[$GEMINI_API_KEY$GOOGLE_GEMINI_BASE_URL]"',
                f"touch {self.d}/outside", *(f"{connect} {at} 2>&1 | tail -1" for at in (f"127.0.0.1 {here.getsockname()[1]}", "1.1.1.1 443")),
                "sed -i.bak s/old/new/ code.txt", f"({mark} >/dev/null 2>&1 &)"])
            ending, first = self.ask(inst, "Change code.txt.", runs(tries), answers({"text": "the edit is done"}))
            here.settimeout(0)
            self.assertRaises(BlockingIOError, here.accept)
        self.assertEqual((ending, first.output.strip(), file.read_text()), ("ok", "the edit is done", "new line\n"), first)
        for word in (str(inst.write_zone), "not a tty", "A-FILE", "[]", "[exit code 0, "):
            self.assertIn(word, self.heard[-1])
        for word in ("THE-KEY", KEY, "not-a-key"):
            self.assertNotIn(word, self.heard[-1])
        self.assertFalse((self.d / "outside").exists())
        self.assertEqual(self.heard[-1].count("Error: [Errno "), 2, "two connections that it was not given")
        left = subprocess.run(["ps", "-axo", "args"], capture_output=True, text=True, errors="replace").stdout
        self.assertNotIn(str(inst.state_dir), left)
        self.assertNotIn(mark, left)
        self.assertEqual(first.tokens["input"], 20)
        told = list(agents.STEPS["antigravity"](self.output()))
        self.assertIn((doing.RUNS, "Look around"), [(e.does, e.subject) for e in told if isinstance(e, doing.Began)])
        self.assertEqual(sum(isinstance(e, doing.Ended) for e in told), 1)
        ending, second = self.ask(inst, "What did you change?", answers({"text": "going on"}), resume=first.session_id)
        self.assertEqual((ending, second.output.strip(), second.session_id), ("ok", "going on", first.session_id), second)
        for words in ("Change code.txt.", "A-FILE", "the edit is done", "What did you change?"):
            self.assertIn(words, self.heard[-1])

    def test_its_own_tool_for_commands_does_nothing(self):
        inst = self.new()
        ending, out = self.ask(inst, "Try it.", answers(uses("run_command", CommandLine=f"touch {inst.write_zone}/made", WaitMsBeforeAsync=5000,
                                                             toolSummary="Make a file")), answers({"text": "it did not go"}))
        self.assertEqual((ending, out.output.strip()), ("ok", "it did not go"), out)
        self.assertEqual(sorted(p.name for p in inst.write_zone.iterdir()), [])
        self.assertIn("deny rule", self.heard[-1])

    def test_the_longest_prompt_that_it_gets_arrives_whole(self):
        inst, words = self.new(), " ".join(f"word-{i}" for i in range(20_000))
        note = len(json.loads(self.adapter.launch(inst, "", Decimal("1")).stdin)["message"]["content"].encode())
        words = words[:agents.ANTIGRAVITY_LONGEST - note - 15] + " That was all."
        with self.assertRaises(limits.ConfigError):
            self.adapter.launch(inst, words + "..", Decimal("1"))
        ending, out = self.ask(inst, words, answers({"text": "I did"}))
        self.assertEqual((ending, out.output.strip()), ("ok", "I did"), out)
        self.assertIn(words, self.heard[0])

    def test_an_answer_that_breaks_off_is_asked_for_again(self):
        def half(asked: str):
            code, headers, said = answers({"text": "half an ans"}, why="")

            def breaks():
                yield from said
                raise http.client.IncompleteRead(b"")
            return code, headers, breaks()
        ending, out = self.ask(self.new(), "Try it.", half, answers({"text": "the whole answer"}))
        self.assertEqual((ending, out.output.strip(), len(self.heard)), ("ok", "the whole answer", 2), out)

    def test_after_replies_that_grew_too_long_its_session_goes_on(self):
        inst = self.new()
        ending, out = self.ask(inst, "Write a book.", *(answers({"text": "It was"}, why="MAX_TOKENS") for _ in range(9)))
        self.assertEqual((ending, out.cut, out.stop), ("error", "reply", None), out)
        ending, out = self.ask(inst, "In pieces, please.", answers({"text": "Chapter one"}), resume=out.session_id)
        self.assertEqual((ending, out.output.strip()), ("ok", "Chapter one"), out)
        self.assertIn("Write a book.", self.heard[-1])

    def test_a_model_that_it_does_not_know_is_said_with_those_it_knows(self):
        self.works_with("gemini-0")
        ending, out = self.ask(self.new(), "Try it.")
        self.assertRegex(out.output, r"^Antigravity does not know the model gemini-0, only gemini-[a-z0-9., -]+ gemini-4-hydrogen, "
                                     r"gemini-[a-z0-9., -]+\. After `agy update` it may know more$")
        self.assertEqual((ending, type(out.stop), self.heard), ("error", agents.Gone, []))

    def test_a_level_that_a_model_does_not_have_is_said_with_those_it_has(self):
        self.works_with("gemini-3.1-pro-medium")
        _, out = self.ask(self.new(), "Try it.")
        self.assertEqual((out.output.partition(". ")[0], type(out.stop)), (
            "Antigravity does not know the model gemini-3.1-pro-medium, only gemini-3.1-pro-high, gemini-3.1-pro-low", agents.Gone))

    def test_each_model_that_it_knows_is_asked_for_by_the_name_that_sia_expects(self):
        """By that name the gateway tells what the work needs from what is asked for beside it, and the login asks by it."""
        asked, google = [], gemini.Gemini()

        def service(gateway, path: str, headers: dict, body: bytes):
            asked.append(path)
            return answers({"text": "yes"})
        self.works_with("gemini-0")
        known = self.ask(self.new(), "Try it.")[1].output.partition(", only ")[2].partition(". ")[0].split(", ")
        self.assertIn("gemini-4-hydrogen", known)
        self.upstream = service
        for model in (*known, "gemini-3.1-pro-low"):
            with self.subTest(model):
                asked.clear()
                self.works_with(model)
                self.assertEqual(self.ask(self.new(), "Try it.")[0], "ok")
                self.assertTrue(google.asks_for(model, asked[0], b""), asked[0])
                self.assertEqual(google.question(model, [])[0].partition(":")[0], asked[0].partition(":")[0])

    @unittest.skipIf(LINUX, "the Linux sandbox has no network")
    def test_it_reports_to_nobody_and_its_commands_keep_the_way_out(self):
        asked = []
        with socket.create_server(("127.0.0.1", 0)) as proxy:
            port = proxy.getsockname()[1]
            self.rules = ["(deny network-outbound)", f'(allow network-outbound (remote ip4 "localhost:{port}"))']
            launcher.use_network(launcher.checked_network({"proxy": f"http://127.0.0.1:{port}"}))
            self.addCleanup(launcher.use_network, launcher.Network(said=False))
            threading.Thread(target=lambda: asked.append(proxy.accept()[0].recv(99)), daemon=True).start()
            ending, out = self.ask(self.new(), "Try it.", runs("curl -sS -m 5 https://its-command.invalid 2>&1"), answers({"text": "it goes out"}))
            proxy.settimeout(0)
            self.assertRaises(BlockingIOError, proxy.accept)  # nor afterwards
        self.assertEqual((ending, out.output.strip()), ("ok", "it goes out"), out)
        self.assertEqual([x.split(b" HTTP")[0] for x in asked], [b"CONNECT its-command.invalid:443"], self.heard[-1])

    def test_a_refusal_of_the_service_is_what_stops_the_call(self):
        self.works_with("gemini-4-hydrogen-high")  # how hard it shall think: the service is asked for the model without that
        for reply, ending, stop in (
                (refuses(400, "INVALID_ARGUMENT", "API key not valid.", {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}),
                 "login", agents.Login),
                (refuses(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota.", {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}),
                 "quota", agents.Quota),
                (refuses(429, "RESOURCE_EXHAUSTED", "Your project has exceeded its monthly spending cap."), "quota", agents.Quota),
                (refuses(402, "FAILED_PRECONDITION", "Your Prepay credit balance is depleted."), "quota", agents.Quota),
                (refuses(404, "NOT_FOUND", "models/gemini-4-hydrogen is not found for API version v1beta"), "error", agents.Gone)):
            with self.subTest(ending):
                code, headers, said = reply
                said = b"".join(said)
                got, out = self.ask(self.new(), "Try it.", *((code, headers, iter([said])) for _ in range(40)))
                self.assertEqual((got, type(out.stop)), (ending, stop), out)

    def test_it_reads_the_guides_its_prompt_names_and_changes_a_file_with_its_own_tools(self):
        guide = re.compile(r"/[^\s\\\"]+/skills/poteto-mode/(?:worker|SKILL)\.md")
        inst = self.new()
        file = inst.write_zone / "code.txt"
        file.write_text("old line\n")
        ending, out = self.ask(inst, calls.WORKER, lambda asked: answers(*(uses("read_file", Path=p) for p in sorted(set(guide.findall(asked))))),
                               answers(uses("edit_file", Path=str(file), Target="old line", Replacement="new line")), answers({"text": "done"}))
        self.assertEqual((ending, out.output.strip(), file.read_text()), ("ok", "done", "new line\n"), out)
        for name in ("SKILL.md", "worker.md"):
            first = (PSTACK / "skills/poteto-mode" / name).read_text().split("\n\n")[1].strip()
            self.assertIn(json.dumps(first)[1:-1], self.heard[1], f"it did not read {name}")
        self.assertEqual(self.said(), [])
        told = [(e.does, e.subject.rpartition("/")[2]) for e in agents.STEPS["antigravity"](self.output()) if isinstance(e, doing.Began)]
        self.assertEqual(list(dict.fromkeys(told)), [(doing.READS, "SKILL.md"), (doing.READS, "worker.md"), (doing.CHANGES, "code.txt")])


@unittest.skipUnless(LIVE, "set SIA_LIVE_ANTIGRAVITY=1 to run the installed agy")
class TheRealProgram(InTheSandbox):
    def program(self) -> str:
        return LIVE if "/" in LIVE else str(launcher.program_file("antigravity"))


if __name__ == "__main__":
    unittest.main()
