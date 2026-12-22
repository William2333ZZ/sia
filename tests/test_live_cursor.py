"""The installed cursor-agent reads the pstack guide its kickoff names, with its own file reader, in the real sandbox.

Runs only with SIA_LIVE_CURSOR=1, on a Mac with cursor-agent installed. It costs nothing: the Kernel's gateway answers
with a script instead of asking a model, there is no login, and the sandbox reaches no address but the gateway. Run it
after Cursor updates itself, since what its reader does before it opens a file is Cursor's own business:
    SIA_LIVE_CURSOR=1 python3 -m unittest tests.test_live_cursor -v    # about 20 seconds
"""

from __future__ import annotations

import json
import os
import re
import types
import unittest
from decimal import Decimal
from unittest import mock

from kernel import agents, calls, launcher
from tests.test_prompt_prereqs import PSTACK, Case

TOLD = re.compile(r"/[^\s\\]+/skills/poteto-mode/(?:worker|SKILL)\.md")  # the guide paths in a prompt


def scripted(gateway, path: str, headers: dict, body: bytes):
    """In place of the model endpoint: ask Cursor to Read every guide the prompt names, then say done."""
    asked = json.loads(body)["messages"]
    if any(m["role"] == "tool" for m in asked):
        delta, why = {"content": "done"}, "stop"
    else:
        guides = sorted(set(TOLD.findall(json.dumps([m["content"] for m in asked if m["role"] == "user"]))))
        delta, why = {"tool_calls": [{"index": i, "id": f"t{i}", "type": "function", "function": {
            "name": "Read", "arguments": json.dumps({"path": p})}} for i, p in enumerate(guides)]}, "tool_calls"
    chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m"}
    said = [{**chunk, "choices": [{"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": None}]},
            {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": why}]},
            {**chunk, "choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}]
    lines = [f"data: {json.dumps(c)}\n\n".encode() for c in said] + [b"data: [DONE]\n\n"]
    return 200, {"Content-Type": "text/event-stream"}, iter(lines)


@unittest.skipUnless(os.environ.get("SIA_LIVE_CURSOR") == "1", "set SIA_LIVE_CURSOR=1 to run the installed cursor-agent")
class CursorsOwnReader(Case):
    TEMP = "/private/tmp"  # short enough for the gateway's socket

    def test_it_reads_the_guides_its_prompt_names_in_every_role(self):
        key = self.k.home.parent / "model.key"
        key.write_text("zz-test-key-0123456789abcdef\n")
        key.chmod(0o600)
        raw = {"cursor": {"base_url": "https://api.example.invalid/v1", "key_file": str(key),
                          "limits": {"per_call": 10 ** 6, "per_run": 10 ** 6, "per_day": 10 ** 6}}}
        (self.k.home / "kernel" / "config.json").write_text(json.dumps(raw))
        adapter = agents.CursorAdapter(agents.cursor_settings(raw["cursor"]))
        for n, role in enumerate(("implementer", "reviewer", launcher.TRIAGE), 1):
            with self.subTest(role=role), mock.patch.object(agents.Gateway, "upstream", scripted), \
                    mock.patch.object(launcher, "network_rules", lambda program: ["(deny network-outbound)"]):
                inst = calls.new_instance(self.k, self.a, role, "cursor")
                calls.call(self.k, self.a, adapter, inst, calls.WORKER, Decimal("1"),
                           types.SimpleNamespace(call_timeout_seconds=90), lambda: 90.0)
                out = next((self.k.runs_dir / self.a["id"]).glob(f"{n:03d}-*.out")).read_text()
                read = [e["tool_call"]["readToolCall"] for e in map(json.loads, out.splitlines())
                        if e.get("type") == "tool_call" and e.get("subtype") == "completed"]
                got = {r["args"]["path"].rsplit("/", 1)[1]: r["result"].get("success", {}).get("content") or r["result"]
                       for r in read}
                self.assertEqual(sorted(got), ["SKILL.md", "worker.md"])
                for name, text in got.items():
                    self.assertEqual(text, (PSTACK / "skills/poteto-mode" / name).read_text())
