"""The model gateway on macOS (ADR-0042): a relay launch's sandbox opens the gateway's port and socket and nothing else; an upstream 401 ends
the call as a login problem and nothing more of it goes upstream; the gateway reads the relaying program's own section of the Kernel config;
a cap's words name the program whose settings were read. No network and no sandbox here: the profile is only read and upstream is a fake send."""

import json, os, tempfile, unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from kernel import agents, launcher
from kernel.limits import ConfigError

KEY, ASK = "zz-test-key-0123456789abcdef", b'{"model":"m","input":"hi"}'
USAGE = b'{"usage":{"input_tokens":100,"output_tokens":20}}'  # 120 tokens


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(os.path.realpath(tmp.name))
        (self.d / "ws" / "impl").mkdir(parents=True)
        (self.d / "ws" / "review").mkdir()
        self.key = self.d / "key"
        self.key.write_text(KEY + "\n")
        self.key.chmod(0o600)
        self.inst = launcher.Instance("implementer", self.d / "ws", self.d / "state", "opencode", keychain=False)
        self.opencode = {"binary": "/b", "provider": "gw", "model": "m", "base_url": "https://gateway.invalid/v1",
                         "key_file": str(self.key), "limits": {"per_call": 10 ** 6, "per_run": 10 ** 6, "per_day": 10 ** 6}}
        self.sent = []

    def upstream(self, status=200, body=b"{}"):
        """A fake upstream: it answers every request the same way and notes each one it gets."""
        def send(path, sent, body_sent):
            self.sent.append((path, sent.get("Authorization")))
            return status, {"Content-Type": "application/json"}, iter([body])
        return send

    def ask(self, gw, send):
        """One request through the gateway, read to its end and booked: (the reply, what the program receives)."""
        reply = gw.handle("POST", "/responses", ASK, send)
        out = b"".join(reply.chunks)
        reply.done()
        return reply, out

    def gateway(self, program="opencode", config=None):
        return agents.gateway(self.d / "kernel", "a-1", {"opencode": self.opencode} if config is None else config, program)


class TheSandboxRules(Case):
    """A relay launch's macOS profile opens the gateway's port and this call's socket; no other launch opens either."""

    def lines(self, launch):
        return launcher.build_profile(self.inst, launch=launch).splitlines()

    def test_a_relay_launch_adds_exactly_the_gateways_port_and_socket(self):
        relay = agents.OpenCodeAdapter(agents.opencode_settings(self.opencode)).launch(self.inst, "hi", Decimal("1"))
        plain, lines = self.lines(launcher.PLAIN), self.lines(relay)
        port = f'(allow network-outbound (remote ip4 "localhost:{launcher.GATEWAY_PORT}"))'
        sock = f"(allow network-outbound (remote unix-socket (path-literal {json.dumps(str(self.inst.state_dir / launcher.GATEWAY_SOCKET))})))"
        self.assertEqual([x for x in lines if x not in plain], [port, sock])
        self.assertEqual(list(relay.argv[4:6]), [str(self.inst.state_dir / launcher.GATEWAY_SOCKET), str(launcher.GATEWAY_PORT)])
        # A profile takes the last rule that matches: each allow has to come after the deny it lifts.
        for allow, deny in ((port, '(deny network-outbound (remote ip4 "localhost:*"))'),
                            (sock, "(deny network-outbound (remote unix-socket))")):
            self.assertGreater(lines.index(allow), lines.index(deny), allow)

    def test_no_other_launch_gets_either(self):
        fake = agents.FakeOpenCodeAdapter({}).launch(self.inst, "hi", Decimal("1"))
        for launch in (launcher.PLAIN, fake, launcher.Launch(("x",), grants=("codex-preferences",))):
            text = "\n".join(self.lines(launch))
            self.assertNotIn(launcher.GATEWAY_SOCKET, text, launch)
            self.assertNotIn(f"localhost:{launcher.GATEWAY_PORT}", text, launch)


class ARefusedKey(Case):
    """Upstream answers 401: the model key was refused. The call ends as a login problem; nothing more goes upstream."""

    def test_the_answer_reaches_the_program_and_the_call_ends_as_a_login_problem(self):
        gw, refused = self.gateway(), self.upstream(401, b'{"error":"bad key ' + KEY.encode() + b'"}')
        reply, out = self.ask(gw, refused)
        self.assertEqual((reply.status, out), (401, b'{"error":"bad key [key]"}'))
        self.assertIsInstance(gw.ended_by(), agents.Login)
        with mock.patch.object(agents, "AFTER_CAP_SECONDS", 0):
            self.assertTrue(gw.cut(), "the Kernel ends the call")
        self.assertIn("401", gw.hit_text)
        self.assertNotIn(KEY, gw.hit_text)
        _, out = self.ask(gw, refused)
        self.assertIn(b"401", out)
        self.assertEqual(self.sent, [("/responses", f"Bearer {KEY}")], "the rest of the call did not go upstream")
        for status in (200, 400, 403, 429, 500, 503):  # any other answer is not a login problem
            other, self.sent = self.gateway(), []
            for _ in range(2):
                self.ask(other, self.upstream(status))
            self.assertEqual((other.ended_by(), len(self.sent)),
                             (agents.Unavailable() if status >= 500 else None, 2), status)


class TheSettings(Case):
    """The gateway reads the relaying program's own section of the Kernel config; a cap's words name that program."""

    def test_it_reads_the_section_of_the_program_that_relays(self):
        gw = self.gateway(config={"opencode": self.opencode, "codex": {"binary": "/c"}, "mcode": 7})
        self.assertEqual((gw.settings.provider, gw.settings.model, gw.settings.key_file), ("gw", "m", self.key))
        for program, config in (("fake-opencode", {"opencode": self.opencode}), ("codex", {"opencode": self.opencode}),
                                ("opencode", {})):
            with self.assertRaises(ConfigError, msg=program):
                self.gateway(program, config)

    def test_the_cap_text_names_the_settings_it_read(self):
        class Other:
            """Settings of another relaying program: what its cap says must name it, not OpenCode."""
            section, key_file, limits, wire = "other", self.key, {**self.opencode["limits"], "per_call": 1}, agents.Chat()

        def cap_text(settings):
            gw = agents.Gateway(settings, self.d / "kernel", "a-1")
            self.ask(gw, self.upstream(200, USAGE))
            refused, _ = self.ask(gw, self.upstream(200, USAGE))
            self.assertEqual((refused.status, gw.hit), (429, "per_call"))
            return gw.hit_text

        opencode = cap_text(agents.opencode_settings({**self.opencode, "limits": {**self.opencode["limits"], "per_call": 1}}))
        self.assertIn("OpenCode used 120 tokens", opencode)
        self.assertIn("opencode.limits.per_call", opencode)
        other = cap_text(Other())
        self.assertIn("Other used 120 tokens", other)
        self.assertIn("other.limits.per_call", other)
        self.assertNotIn("opencode", other.lower())


if __name__ == "__main__":
    unittest.main()
