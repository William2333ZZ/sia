"""`sia cursor-login`: the model that Cursor works with is asked for, tried and stored, and the key is shown nowhere. And
the word that `sia doctor` has the program itself say.

It runs as a person runs it, in a terminal of its own, against a model service on this machine and a program that works
with it (tests/model_service.py). That program really starts in the sandbox and reaches the service through the Kernel's
gateway.

python3 -m unittest tests.test_model_login -v
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from kernel import agents, doctor, launcher, model_login, runs
from kernel.supervisor import Kernel
from tests import at_terminal, model_service
from tests.model_service import KEY, MODEL
from tests.test_start import A_DAY, A_RUN, NAMED, SECRET, SERVICE, SIA, tree

FAIL = "FAIL"


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a home's path may only be so long (model_login.no_room)
        self.addCleanup(tmp.cleanup)
        self.person = Path(os.path.realpath(tmp.name))
        self.home = self.person / "a home"
        self.service = model_service.Service(self)
        self.program = model_service.install(self.person)
        self.config = doctor.make_home(self.home, None, 60, None)
        self.stored = self.home / "kernel/credentials/cursor-key"

    def raw(self) -> dict:
        return json.loads(self.config.read_text())

    def everything(self) -> str:
        """Each file of the home that is not the key's own, as text."""
        return "".join(v.decode(errors="replace") for k, v in tree(self.home).items() if self.home / k != self.stored)

    def login(self, *answers: tuple[str, str], **env: str) -> tuple[int, str]:
        env = {"HOME": str(self.person), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8", **env}
        code, out = at_terminal.run([*SIA, "--home", str(self.home), "cursor-login"], list(answers), env, self.person)
        self.assertNotIn("Traceback", out)
        for text in (out, self.everything()):
            for i in range(len(KEY) - 7):
                self.assertNotIn(KEY[i:i + 8], text, "a part of the key was shown or written")
        return code, out

    def answers(self, address: str = "", model: str = "", key: str = "") -> list[tuple[str, str]]:
        return [(SERVICE, address), (NAMED, model), (SECRET, key)]

    LIMITS = [(A_RUN, "0.5"), (A_DAY, "30")]


class Asking(Case):
    def test_nothing_is_written_before_the_model_answered_and_then_all_of_it(self):
        before = tree(self.home)
        code, out = self.login(*self.LIMITS, *self.answers(self.service.address, MODEL, "zz-another-key"), (SERVICE, "n"))
        self.assertEqual((code, self.raw(), self.stored.exists()), (runs.EXIT_PAUSED, json.loads(before["kernel/config.json"]), False), out)
        self.assertEqual(list(self.stored.parent.glob("*")), [], "the refused key is left behind")
        code, out = self.login(*self.LIMITS, *self.answers(self.service.address, MODEL, KEY))
        self.assertEqual(code, runs.EXIT_OK, out)
        self.assertEqual(self.raw()["cursor"], {"base_url": self.service.address, "key_file": str(self.stored), "model": MODEL,
                                                "limits": {"per_call": 500_000, "per_run": 500_000, "per_day": 30_000_000}})
        self.assertEqual((self.stored.read_text(), self.stored.stat().st_mode & 0o777, self.stored.parent.stat().st_mode & 0o777),
                         (KEY + "\n", 0o600, 0o700))
        self.assertEqual(len(self.service.asked), 1)

    def test_an_answer_that_cannot_be_right_is_asked_again_and_a_key_is_never_said_back(self):
        nothing = socket.create_server(("127.0.0.1", 0))
        closed = f"https://127.0.0.1:{nothing.getsockname()[1]}/v1"
        nothing.close()
        (self.person / "two.txt").write_text(f"key: {KEY}\n")
        a = self.service.address
        code, out = self.login(
            (A_RUN, "many"), ("'many' is not a number", "1"), (A_DAY, "2"),
            (SERVICE, a.replace("https", "http")), ("starting with https://", a + "?key=" + "x" * 9),
            ("starting with https://", closed), (NAMED, "a model"), ("with no spaces", MODEL),
            *((SECRET, x) for x in ("short", KEY[:12] + " " + KEY[12:], "~/no-such-file", "~/two.txt", KEY)),
            *self.answers(), *self.answers(a))
        self.assertEqual((code, self.raw()["cursor"]["base_url"]), (runs.EXIT_OK, a), out)
        self.assertEqual(out.count("That is no key"), 2, out)
        self.assertIn("That file cannot be read (No such file", out)
        self.assertIn("That file does not hold a key alone", out)
        self.assertEqual(out.count("The address cannot be reached: nothing answers there"), 2, out)

    def test_each_refusal_is_said_in_plain_words_with_what_the_service_said_of_it(self):
        ok = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}
        for broken, words, said in (
                ((401, {"error": {"message": f"Incorrect API key provided: {KEY[:12]}***"}}), "refused the key (HTTP 401)", ""),
                ((403, {"error": {"message": f"{KEY[-8:]} is not allowed"}}), "refused the key (HTTP 403)", ""),
                ((400, {"error": {"message": f"no plan for ...{KEY[-9:]}"}}), "turned the request down (HTTP 400)", ""),
                ((400, {"error": {"message": "unknown model"}}), "turned the request down (HTTP 400)", "unknown model"),
                ((404, "<html>no such page</html>"), "usually ends in /v1", ""),
                ((200, "<html>welcome</html>"), "usually ends in /v1", ""),
                ((402, {"error": {"message": "top up first"}}), "plan or credit", "top up first"),
                ((429, {"error": {"message": "slow down"}}), "plan or credit", "slow down"),
                ((503, {"error": {"message": "in repair"}}), "a fault of its own (HTTP 503)", "in repair"),
                ((200, {"choices": [{**ok["choices"][0], "finish_reason": "length"}]}), "gave no answer that SIA can use", "finish_reason length")):
            with self.subTest(status=broken[0], words=words):
                self.service.broken = broken
                code, out = self.login(*self.LIMITS, *self.answers(self.service.address, MODEL, KEY), (SERVICE, "n"))
                told = out.split(FAIL)[1].split("\n")[0]
                self.assertIn(words, told)
                self.assertIn(f" It said: {said}" if said else ".", told)
                self.assertEqual("It said" in told, bool(said), told)
                self.assertEqual((code, "cursor" in self.raw()), (runs.EXIT_PAUSED, False))

    def test_a_key_can_come_from_a_file_which_is_copied(self):
        theirs = self.person / "my key.txt"
        theirs.write_text(KEY + "\n")
        for typed in ("'" + str(theirs) + "'", "~/my\\ key.txt"):
            with self.subTest(typed=typed):
                code, out = self.login(*([] if "cursor" in self.raw() else self.LIMITS),
                                       *self.answers(self.service.address, MODEL, typed))
                self.assertEqual((code, self.stored.read_text()), (runs.EXIT_OK, KEY + "\n"), out)
                self.assertEqual(self.raw()["cursor"]["key_file"], str(self.stored))
                self.stored.write_text("")

    def test_run_again_it_changes_what_is_answered_and_keeps_the_rest(self):
        self.login(*self.LIMITS, *self.answers(self.service.address, MODEL, KEY))
        raw = self.raw()
        raw["cursor"].update(models={"reviewer": "another"}, limits={"per_call": 1, "per_run": 2, "per_day": 3})
        self.config.write_text(json.dumps(raw))
        code, out = self.login(*self.answers())
        self.assertEqual((code, self.raw(), self.stored.read_text()), (runs.EXIT_OK, raw, KEY + "\n"), out)
        self.assertNotIn(A_RUN, out)

    def test_ctrl_c_while_the_model_is_asked_leaves_the_home_as_it_was(self):
        before = self.raw()
        waits = threading.Event()
        self.addCleanup(waits.set)
        self.service.answer = lambda *a: (waits.wait(60), (503, ""))[1]
        code, out = self.login(*self.LIMITS, *self.answers(self.service.address, MODEL, KEY), ("one word", "\x03"))
        self.assertEqual((code, self.raw(), list(self.stored.parent.glob("*"))), (runs.EXIT_PAUSED, before, []), out)
        self.assertIn("Nothing was stored", out)

    def test_without_a_terminal_it_asks_nothing_and_shows_no_key(self):
        p = subprocess.run([*SIA, "--home", str(self.home), "cursor-login"], input=KEY + "\n", capture_output=True, text=True,
                           env={"HOME": str(self.person), "PATH": os.environ["PATH"]})
        self.assertEqual(p.returncode, runs.EXIT_PAUSED, p.stdout + p.stderr)
        self.assertIn("no terminal to ask in", p.stdout)


class ANewHome(Case):
    def test_where_the_path_leaves_no_room_for_a_call_no_home_is_made(self):
        for far, fits in ((61, True), (62, False)):
            home = Path("/tmp") / ("x" * (far - len("/tmp/")))
            self.assertEqual(model_login.no_room(home, "cursor") == "", fits)
            self.assertEqual(model_login.no_room(home, "claude-code"), "")
            longest = home / "run" / "a-10000" / "001-implementer" / agents.GATEWAY_SOCKET
            self.assertEqual(len(str(longest)) <= agents.SOCKET_PATH_MAX, fits)
        p = subprocess.run([*SIA, "init", str(self.person / ("y" * 60)), "--minutes", "60"], capture_output=True, text=True)
        self.assertEqual((p.returncode, (self.person / ("y" * 60)).exists()), (2, False))
        self.assertIn("is too long: Cursor needs a home", p.stderr)

    def test_until_it_has_a_model_doctor_and_serve_name_the_command(self):
        env = {"HOME": str(self.person), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8"}
        for command, code in ((["doctor"], 1), (["serve", "--until-idle"], 2)):
            p = subprocess.run([*SIA, "--home", str(self.home), *command], env=env, capture_output=True, text=True)
            self.assertEqual(p.returncode, code, p.stdout + p.stderr)
            self.assertIn("cursor-login", p.stdout)
            self.assertNotIn("Traceback", p.stdout + p.stderr)
        p = subprocess.run([*SIA, "--home", str(self.home), "status"], env=env, capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stderr), (0, ""), p.stdout)


class OneWord(Case):
    """model_login.check, as `sia doctor` and `sia start` run it."""

    def setUp(self) -> None:
        super().setUp()
        code, out = self.login(*self.LIMITS, *self.answers(self.service.address, MODEL, KEY))
        self.assertEqual(code, runs.EXIT_OK, out)
        self.service.asked.clear()

    def doctor(self) -> tuple[int, str]:
        p = subprocess.run([*SIA, "--home", str(self.home), "doctor"], capture_output=True, text=True,
                           env={"HOME": str(self.person), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8"})
        self.assertNotIn("Traceback", p.stdout + p.stderr)
        self.assertNotIn(KEY, p.stdout + p.stderr)
        self.assertEqual(list((self.home / "run").glob("*")), [])
        return p.returncode, p.stdout

    def test_the_program_reaches_its_model_from_the_sandbox_and_gets_no_real_key(self):
        self.program.write_text(self.program.read_text().replace(
            'said["api_key"]}', 'said["api_key"]}, method="POST"').replace("sys.stdin.read()", 'sys.stdin.read() + " " + config'))
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertIn("ok    Cursor reaches its model and answers in the sandbox", out)
        (model, prompt), = self.service.asked
        self.assertTrue(prompt.startswith("Reply with one word: ok "), "it was sent to its guide first")
        self.assertNotIn(KEY, prompt)
        used = json.loads((self.home / "kernel/state/tokens.json").read_text())
        self.assertEqual(used["used"], 26, "the two questions count for the day")

    def test_a_key_that_no_longer_works_fails_with_the_command_that_changes_it(self):
        self.stored.write_text("zz-a-key-from-last-year\n")
        code, out = self.doctor()
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"FAIL  Cursor cannot work: .*HTTP 401.*\n        fix: Run `sia --home '.*' cursor-login`")

    def test_a_key_that_others_can_read_is_not_used(self):
        self.stored.chmod(0o644)
        code, out = self.doctor()
        self.assertEqual((code, self.service.asked), (1, []), out)
        self.assertRegex(out, f"FAIL  .*{re.escape(str(self.stored))}.*mode 600")

    def test_a_home_with_a_section_written_by_hand_needs_nothing_new(self):
        raw = self.raw()
        del raw["cursor"]["model"]  # as the first ones were
        raw["cursor"]["limits"] = {"per_call": 10 ** 6, "per_run": 10 ** 6, "per_day": 10 ** 6}
        self.config.write_text(json.dumps(raw))
        self.assertEqual(model_login.missing(Kernel(self.home)), "")
        self.assertEqual(agents.cursor_settings(raw["cursor"]).model, "MiniMax-M4")

    def test_a_program_that_does_not_answer_is_ended(self):
        self.program.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(600)\n")
        with mock.patch.object(model_login, "TRY_SECONDS", 2), mock.patch.object(launcher, "HOME", self.person):
            k = Kernel(self.home)
            k.config.read_machine()
            why = model_login.check(k, "cursor")
        self.assertIn("no answer in 2 seconds", why)
        self.assertEqual(list((self.home / "run").glob("*")), [])


if __name__ == "__main__":
    unittest.main()
