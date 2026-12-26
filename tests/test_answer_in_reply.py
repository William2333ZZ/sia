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
ASKED = 'The reviewer passed the change. Write {"done": "<one paragraph>"}.'


class InARun(Case):
    def test_finished_work_lands_when_the_last_answer_is_in_the_reply(self):
        script = implementer_ok()
        script["turns"][-1] = {"say": json.dumps(DONE)}
        self.home.config(script)
        self.home.file_and_approve()
        ran = self.home.sia("serve", "--until-idle")
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"], ran.stdout + ran.stderr)
        self.assertEqual([e["role"] for e in self.home.events("result_in_reply")], ["implementer"])

    def test_a_program_that_names_no_next_step_is_stopped_as_before(self):
        script = implementer_ok()
        script["turns"] = [{"say": '{"status": "working"}'}] * 12
        self.home.config(script)
        self.home.file_and_approve()
        self.home.sia("serve", "--until-idle")
        self.assertEqual([a["status"] for a in self.home.attempts()], ["failed"])
        self.assertEqual(len(self.home.events("call_finished")), 2)


class OneCall(unittest.TestCase):
    def answer(self, reply: str, file: str | None = None, ending: str = "ok", question: str = "", prompt: str = ASKED):
        with tempfile.TemporaryDirectory() as tmp:
            zone = Path(tmp) / "impl" / ".sia"
            zone.mkdir(parents=True)
            if file is not None:
                (zone / "result.json").write_text(file)
            (zone / "question.md").write_text(question)
            k = types.SimpleNamespace(record=types.SimpleNamespace(event=lambda *a, **kw: None))
            a = {"id": "a-0001", "workspace": tmp, "history": []}
            return workflow_host.after_call(k, a, "implementer", ending, "", Path(tmp), prompt, reply)["result"]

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

    def test_what_is_said_beside_a_question_is_no_answer_yet(self):
        # The program goes on once it has its answer, and may judge otherwise then.
        asked, passed = {"question": "Is this meant?", "prompt": 'Write {"verdict": "pass" | "fail"}.'}, '{"verdict": "pass"}'
        self.assertIsNone(self.answer(passed, **asked))
        self.assertIsNone(self.answer("", file=passed, **asked))

    def test_a_reply_that_holds_nothing_the_prompt_names_is_no_answer(self):
        for reply in ('{"status": "working"}', '{"": 1}', "{}"):
            with self.subTest(reply=reply):
                self.assertIsNone(self.answer(reply))
        self.assertEqual(self.answer(json.dumps(DONE), prompt="\u5199done\u6216give_up\u3002"), DONE)

    def test_half_of_a_character_does_not_stop_the_kernel(self):
        broken = '{"done": "It greets \\ud83d"}'
        for got in (self.answer(broken), self.answer("", file=broken)):
            self.assertEqual(got, {"done": "It greets ?"})
            json.dumps(got, ensure_ascii=False).encode()

    def test_a_reply_too_long_to_read_whole_is_no_answer(self):
        self.assertIsNone(self.answer(json.dumps(DONE) + " " * workflow_host.MAX_TEXT + "That is all."))


if __name__ == "__main__":
    unittest.main()
