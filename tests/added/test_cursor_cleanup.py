"""The wording shared by the gateway settings: one base_url sentence, one token status line, and a token record that names no program.

No network and no sandbox here. The model key is a fake one in a temp folder.
"""

import dataclasses
import unittest
from unittest import mock

from kernel import agents, launcher
from kernel.limits import ConfigError
from tests.added.test_cursor import GOOD, Case


class SharedBaseUrl(Case):
    def setUp(self) -> None:
        super().setUp()
        self.k = mock.Mock(home=self.d / "home")

    def why(self, **fields):
        with mock.patch.object(launcher, "hidden", lambda path: True):
            return agents.CursorAdapter(dataclasses.replace(self.settings, **fields)).unready(self.k)

    def test_a_bad_base_url_is_one_sentence_in_both_places(self):
        for bad in ("http://api.example.invalid/v1", "https://user:secret@api.example.invalid/v1",
                    "https://api.example.invalid/v1?x=1", "https://api.example.invalid/v1#f",
                    "api.example.invalid/v1", "https://", ""):
            with self.subTest(base_url=bad):
                said = self.why(base_url=bad).why
                self.assertIn("cursor.base_url", said)
                with self.assertRaises(ConfigError) as e:
                    agents.cursor_settings({**GOOD, "base_url": bad})
                self.assertEqual(said, str(e.exception))


class TokenLines(Case):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.d / "home"
        (self.home / "kernel").mkdir(parents=True)

    def test_a_broken_section_of_either_program_is_its_own_line(self):
        cursor = agents.token_status(self.home / "kernel", {"cursor": {}})
        opencode = agents.token_status(self.home / "kernel", {"opencode": {}})
        self.assertNotIn("\n", cursor)
        self.assertNotIn("\n", opencode)
        self.assertIn("cursor", cursor)
        self.assertEqual(agents.token_status(self.home / "kernel", {"opencode": {}, "cursor": {}}),
                         opencode + "\n" + cursor)

    def test_a_broken_token_record_names_no_program(self):
        f = self.home / "kernel" / "state" / "tokens.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{")
        with self.assertRaises(ConfigError) as e:
            agents.TokenLedger(self.home / "kernel").used("")
        text = str(e.exception)
        self.assertNotIn("OpenCode", text)
        self.assertNotIn("Cursor", text)
        self.assertIn(str(f), text)
        self.assertIn("today", text.lower())
        self.assertIn("delete", text.lower())


if __name__ == "__main__":
    unittest.main()
