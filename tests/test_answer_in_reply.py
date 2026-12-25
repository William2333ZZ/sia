"""What a station answers counts, whether its program writes it into .sia/result.json or gives it as its whole reply.

Live a-0736: Review had passed the change and SIA asked for {"done": ...}. Cursor replied with exactly that JSON, twice, and
wrote no file, so the Run failed and its finished work never landed.

Rerun: bin/test tests.test_answer_in_reply
"""

from __future__ import annotations

import json
import tempfile
import types
import unittest
from pathlib import Path

from kernel import workflow_host
from tests.test_orchestration import Case, implementer_ok

DONE = {"done": "It greets."}


class InARun(Case):
    def test_finished_work_lands_when_the_last_answer_is_in_the_reply(self):
        script = implementer_ok()
        script["turns"][-1] = {"say": json.dumps(DONE)}
        self.home.config(script)
        self.home.file_and_approve()
        ran = self.home.sia("serve")
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"], ran.stdout + ran.stderr)
        self.assertEqual([e["role"] for e in self.home.events("result_in_reply")], ["implementer"])


class OneCall(unittest.TestCase):
    def answer(self, reply: str, file: str | None = None, ending: str = "ok"):
        with tempfile.TemporaryDirectory() as tmp:
            zone = Path(tmp) / "impl" / ".sia"
            zone.mkdir(parents=True)
            if file is not None:
                (zone / "result.json").write_text(file)
            k = types.SimpleNamespace(record=types.SimpleNamespace(event=lambda *a, **kw: None))
            a = {"id": "a-0001", "workspace": tmp, "history": []}
            return workflow_host.after_call(k, a, "implementer", ending, "", Path(tmp), reply)["result"]

    def test_the_whole_reply_is_the_answer(self):
        said = json.dumps(DONE)
        for reply in (said, f"\n{said}\n", f"```json\n{said}\n```", f"```\n{json.dumps(DONE, indent=2)}\n```"):
            with self.subTest(reply=reply):
                self.assertEqual(self.answer(reply), DONE)

    def test_json_inside_other_words_is_no_answer(self):
        # The reply may quote it from the work it looks at.
        said = json.dumps(DONE)
        for reply in ("", "All done.", f"The file says {said}", f"{said}\nThat is all.", f"```json\n{said}\n```\nSee above.",
                      "[1]", '"done"', '{"done": '):
            with self.subTest(reply=reply):
                self.assertIsNone(self.answer(reply))

    def test_the_file_goes_first_and_a_failed_call_gives_no_answer_in_its_reply(self):
        self.assertEqual(self.answer(json.dumps(DONE), file='{"handoff": "review"}'), {"handoff": "review"})
        self.assertEqual(self.answer(json.dumps(DONE), file='{"handoff": '), DONE)
        self.assertIsNone(self.answer(json.dumps(DONE), ending="error"))


if __name__ == "__main__":
    unittest.main()
