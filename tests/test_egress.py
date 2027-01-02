"""The Linux sandbox's way out (kernel/egress.py, ADR-0039): what the relay opens, and what it refuses.

The decisions are pure functions and are tested as such. The relay itself is tested end to end on this machine's own
sockets: a fake proxy stands in for the network and a fake resolver for DNS, so nothing leaves the machine. The boot
that joins the sandbox's port to the relay (agents.EGRESS_BOOT) is run outside any sandbox. Whether all of this works
inside a real bubblewrap sandbox on Linux is for the VM test (docs/linux/vm-test.sh): unproven here.
One command reruns it: python3 -m unittest tests.test_egress -v
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import agents, egress, launcher, supply

HOST = "api.example.com"
PUBLIC4, PUBLIC6 = "93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"


def infos(*addresses: str) -> list:
    return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 443)) for a in addresses]


class Target(unittest.TestCase):
    def ask(self, line: str, hosts=(HOST,)) -> str:
        return egress.target(line.encode() + b"\r\nHost: x\r\n", hosts)

    def refused(self, line: str, status: int, hosts=(HOST,)) -> None:
        with self.assertRaises(egress.Refused) as ctx:
            self.ask(line, hosts)
        self.assertEqual(ctx.exception.status, status, line)

    def test_a_listed_name_on_443_is_the_target(self):
        self.assertEqual(self.ask(f"CONNECT {HOST}:443 HTTP/1.1"), HOST)
        self.assertEqual(self.ask("CONNECT API.Example.COM:443 HTTP/1.0"), HOST)

    def test_only_connect_is_answered(self):
        for line in (f"GET http://{HOST}/ HTTP/1.1", f"POST https://{HOST}/v1 HTTP/1.1", f"connect {HOST}:443 HTTP/1.1",
                     f"CONNECT {HOST}:443 HTTP/2", f"CONNECT {HOST}:443", f"CONNECT  {HOST}:443 HTTP/1.1", ""):
            self.refused(line, 405)

    def test_only_port_443(self):
        for port in ("80", "4430", "0443", "443 ", "", "65536"):
            self.refused(f"CONNECT {HOST}:{port} HTTP/1.1", 405 if port.endswith(" ") else 403)
        self.refused(f"CONNECT {HOST} HTTP/1.1", 403)

    def test_only_a_listed_name_compared_exactly(self):
        for host in ("example.com", f"x.{HOST}", f"{HOST}.evil.test", f"{HOST}.", f"evil.test#{HOST}",
                     f"user@{HOST}", f"{HOST}@evil.test", "evil.test", f"{HOST}%00", "-api.example.com"):
            self.refused(f"CONNECT {host}:443 HTTP/1.1", 403)

    def test_never_an_address(self):
        for host in ("93.184.216.34", "127.0.0.1", "[::1]", f"[{PUBLIC6}]", "2130706433", "0x7f.1", "localhost"):
            self.refused(f"CONNECT {host}:443 HTTP/1.1", 403, hosts=(HOST, host, host.strip("[]")))

    def test_nothing_without_a_list(self):
        self.refused(f"CONNECT {HOST}:443 HTTP/1.1", 403, hosts=())


class Public(unittest.TestCase):
    def test_public_addresses_pass_once_each_in_order(self):
        self.assertEqual(egress.public(HOST, infos(PUBLIC4, PUBLIC6, PUBLIC4)), [PUBLIC4, PUBLIC6])

    def test_this_machine_and_local_networks_are_refused(self):
        for address in ("127.0.0.1", "127.8.9.10", "0.0.0.0", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254",
                        "100.64.0.1", "198.18.0.1", "224.0.0.1", "255.255.255.255", "240.0.0.1", "::1", "::",
                        "fe80::1%en0", "fc00::1", "fd12:3456::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1",
                        "2002:7f00:1::1", "2002:a00:1::1", "64:ff9b::7f00:1", "64:ff9b::a00:1", "64:ff9b:1::a00:1",
                        "2001:db8::1",
                        # IPv6 outside global unicast 2000::/3, which Python's is_global lets through on 3.10 to 3.15:
                        # IPv4-compatible, IPv4-translated, site-local; and NAT64 or mapped even with a public IPv4
                        "::7f00:1", "::a9fe:a9fe", "::808:808", "::ffff:0:7f00:1", "::ffff:0:808:808", "fec0::1",
                        "64:ff9b::808:808", "::ffff:8.8.8.8", "4000::1"):
            with self.subTest(address), self.assertRaises(egress.Refused) as ctx:
                egress.public(HOST, infos(address))
            self.assertEqual(ctx.exception.status, 403)

    def test_ipv6_global_unicast_passes(self):
        for address in (PUBLIC6, "2606:4700:4700::1111", "2a00:1450:4001::1"):
            with self.subTest(address):
                self.assertEqual(egress.public(HOST, infos(address)), [address])

    def test_one_local_address_among_public_ones_refuses_the_name(self):
        with self.assertRaises(egress.Refused):
            egress.public(HOST, infos(PUBLIC4, "127.0.0.1"))

    def test_no_address_or_no_answer_is_refused(self):
        for given in ([], [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("not-an-ip", 443))]):
            with self.subTest(given), self.assertRaises(egress.Refused) as ctx:
                egress.public(HOST, given)
            self.assertEqual(ctx.exception.status, 502)


class FakeProxy:
    """An HTTP proxy on this machine that records each CONNECT and then echoes what it is sent (or refuses)."""

    def __init__(self, answer: bytes = b"HTTP/1.1 200 Connection established\r\n\r\n") -> None:
        self.answer, self.asked = answer, []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.address = self.server.getsockname()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        with conn:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            head, _, rest = data.partition(b"\r\n\r\n")
            self.asked.append(head.split(b"\r\n")[0].decode())
            conn.sendall(self.answer)
            if not self.answer.startswith(b"HTTP/1.1 200"):
                return
            if rest:
                conn.sendall(rest)
            while chunk := conn.recv(4096):
                conn.sendall(chunk)

    def close(self) -> None:
        self.server.close()


class Relayed(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="eg-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = str(self.dir / "egress.sock")
        self.assertLessEqual(len(self.path.encode()), egress.LONGEST_PATH)
        self.proxy = FakeProxy()
        self.addCleanup(self.proxy.close)
        self.resolved: dict[str, list[str]] = {HOST: [PUBLIC4], "local.example.com": ["127.0.0.1"],
                                               "v6.example.com": [PUBLIC6]}

    def relay(self, hosts=(HOST,), proxy="fake") -> egress.Relay:
        r = egress.Relay(hosts, self.proxy.address if proxy == "fake" else proxy,
                         resolve=self.resolve)
        r.start(self.path)
        self.addCleanup(r.stop)
        return r

    def resolve(self, host: str, port: int, type: int = 0) -> list:
        if host not in self.resolved:
            raise socket.gaierror(socket.EAI_NONAME, "nodename nor servname provided, or not known")
        return infos(*self.resolved[host])

    def connect(self, head: bytes) -> tuple[socket.socket, bytes]:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        s.connect(self.path)
        self.addCleanup(s.close)
        try:
            s.sendall(head)
        except (BrokenPipeError, ConnectionResetError):  # a head too long is answered and closed before it all went
            pass
        answer = b""
        while b"\r\n\r\n" not in answer:
            chunk = s.recv(4096)
            if not chunk:
                break
            answer += chunk
        return s, answer

    def test_a_listed_host_is_tunnelled_by_address_through_the_proxy_and_bytes_pass_unread(self):
        self.relay()
        s, answer = self.connect(f"CONNECT {HOST}:443 HTTP/1.1\r\nHost: {HOST}:443\r\n\r\n".encode())
        self.assertTrue(answer.startswith(b"HTTP/1.1 200 "), answer)
        s.sendall(b"\x16\x03\x01 a TLS hello")
        self.assertEqual(s.recv(4096), b"\x16\x03\x01 a TLS hello")
        self.assertEqual(self.proxy.asked, [f"CONNECT {PUBLIC4}:443 HTTP/1.1"])  # the vetted address, never the name

    def test_an_ipv6_address_is_written_in_brackets(self):
        self.relay(hosts=("v6.example.com",))
        _, answer = self.connect(b"CONNECT v6.example.com:443 HTTP/1.1\r\n\r\n")
        self.assertTrue(answer.startswith(b"HTTP/1.1 200 "), answer)
        self.assertEqual(self.proxy.asked, [f"CONNECT [{PUBLIC6}]:443 HTTP/1.1"])

    def test_bytes_sent_with_the_head_are_passed_on(self):
        self.relay()
        s, answer = self.connect(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\nearly".encode())
        rest = answer.partition(b"\r\n\r\n")[2]
        while len(rest) < 5:
            rest += s.recv(4096)
        self.assertEqual(rest, b"early")

    def test_refusals_never_reach_the_proxy(self):
        r = self.relay(hosts=(HOST, "local.example.com"))
        for head, status in ((b"CONNECT other.example.com:443 HTTP/1.1\r\n\r\n", b"403"),
                             (b"CONNECT local.example.com:443 HTTP/1.1\r\n\r\n", b"403"),
                             (f"CONNECT {HOST}:80 HTTP/1.1\r\n\r\n".encode(), b"403"),
                             (f"CONNECT {PUBLIC4}:443 HTTP/1.1\r\n\r\n".encode(), b"403"),
                             (f"GET http://{HOST}/ HTTP/1.1\r\n\r\n".encode(), b"405"),
                             (b"CONNECT " + b"a" * 400 + b".example.com:443 HTTP/1.1\r\n\r\n", b"405"),
                             (b"X" * 9000, b"431")):
            with self.subTest(head[:40]):
                s, answer = self.connect(head)
                self.assertTrue(answer.startswith(b"HTTP/1.1 " + status), answer)
                self.assertEqual(s.recv(4096), b"")  # and closed
        self.assertEqual(self.proxy.asked, [])
        self.assertEqual(r.refused, 7)

    def test_the_hosts_it_did_not_open_are_kept_once_each_with_the_reason_and_ten_at_most(self):
        """A text tells the person which host the tests asked for and why they did not reach it. An address is no host's name."""
        r = self.relay(hosts=(HOST, "v6.example.com", "local.example.com", "gone.example.com"))
        for asked in ("registry.example.com:443", "registry.example.com:443", f"{HOST}:443", "v6.example.com:8443", f"{PUBLIC4}:443",
                      "local.example.com:443", "no_name:443", "no_name:80", "gone.example.com:443"):
            self.connect(f"CONNECT {asked} HTTP/1.1\r\n\r\n".encode())
        kept = {"registry.example.com": egress.UNLISTED, "v6.example.com": egress.OTHER_PORT, "local.example.com": egress.LOCAL,
                "gone.example.com": egress.UNKNOWN}
        self.assertEqual(r.missed, kept)
        for i in range(12):
            self.connect(f"CONNECT h{i}.example.com:443 HTTP/1.1\r\n\r\n".encode())
        self.assertEqual(r.missed, {**kept, **{f"h{i}.example.com": egress.UNLISTED for i in range(6)}})

    def test_a_host_that_it_opened_after_all_was_not_missed(self):
        """An installer asks again. What another port was asked for stays closed."""
        r = self.relay(hosts=(HOST, "v6.example.com"))
        self.connect(b"CONNECT v6.example.com:8443 HTTP/1.1\r\n\r\n")
        self.proxy.answer = b"HTTP/1.1 403 Forbidden\r\n\r\n"
        for host in (HOST, "v6.example.com"):
            self.connect(f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode())
        self.assertEqual(r.missed, {"v6.example.com": egress.OTHER_PORT, HOST: egress.PROXY})
        self.proxy.answer = b"HTTP/1.1 200 Connection established\r\n\r\n"
        for host in (HOST, "v6.example.com"):
            self.connect(f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode())
        self.assertEqual(r.missed, {"v6.example.com": egress.OTHER_PORT})

    def test_a_name_without_an_address_gets_an_answer(self):
        self.relay(hosts=("gone.example.com",))
        _, answer = self.connect(b"CONNECT gone.example.com:443 HTTP/1.1\r\n\r\n")
        self.assertTrue(answer.startswith(b"HTTP/1.1 502 "), answer)

    def test_without_a_proxy_a_host_that_does_not_answer_is_missed(self):
        r = self.relay(proxy=None)
        with mock.patch.object(egress.socket, "create_connection", side_effect=ConnectionRefusedError):
            _, answer = self.connect(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
        self.assertTrue(answer.startswith(b"HTTP/1.1 502 "), answer)
        self.assertEqual(r.missed, {HOST: egress.SILENT})

    def test_the_head_has_one_deadline_however_slowly_it_comes(self):
        r = self.relay()
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(10)
        s.connect(self.path)
        self.addCleanup(s.close)
        head = f"CONNECT {HOST}:443 HTTP/1.1\r\nHost: {HOST}:443\r\n\r\n".encode()
        answer = []

        def read():
            answer.append(s.recv(4096))
        reader = threading.Thread(target=read)
        with mock.patch.object(egress, "HEAD_SECONDS", 1.0):
            reader.start()
            started = time.monotonic()
            for byte in head[:-1]:  # one byte every 0.2 s: each read is quick, the head is never whole
                try:
                    s.sendall(bytes([byte]))
                except OSError:
                    break
                if not reader.is_alive():
                    break
                time.sleep(0.2)
            reader.join(5)
        self.assertLess(time.monotonic() - started, 3)
        self.assertTrue(answer and answer[0].startswith(b"HTTP/1.1 408 "), answer)
        self.assertEqual((r.refused, self.proxy.asked), (1, []))

    def test_a_proxy_that_refuses_is_a_502(self):
        self.proxy.answer = b"HTTP/1.1 403 Forbidden\r\n\r\n"
        self.relay()
        _, answer = self.connect(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
        self.assertTrue(answer.startswith(b"HTTP/1.1 502 "), answer)

    def test_a_proxy_that_is_down_or_breaks_off_is_the_reason_too(self):
        def breaks_off(linger: bytes) -> tuple[str, int]:
            server = socket.create_server(("127.0.0.1", 0))
            self.addCleanup(server.close)

            def once() -> None:
                conn, _ = server.accept()
                conn.recv(4096)
                conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
                conn.close()
            threading.Thread(target=once, daemon=True).start()
            return server.getsockname()

        with socket.create_server(("127.0.0.1", 0)) as gone:
            down = gone.getsockname()
        for proxy, why in ((down, b"could not connect to this machine's proxy"),
                           (breaks_off(struct.pack("ii", 0, 0)), b"gave no usable answer"),
                           (breaks_off(struct.pack("ii", 1, 0)), b"proxy closed the connection")):  # with a reset
            with self.subTest(why):
                r = self.relay(proxy=proxy)
                _, answer = self.connect(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
                self.assertIn(why, answer)
                self.assertEqual(r.missed, {HOST: egress.PROXY})
                r.stop()

    def test_without_a_proxy_it_connects_to_the_vetted_address_on_443(self):
        seen, far = [], []

        def connect(address, timeout=None):
            seen.append(address)
            a, b = socket.socketpair()
            far.append(b)
            return a
        self.relay(proxy=None)
        with mock.patch.object(egress.socket, "create_connection", connect):
            s, answer = self.connect(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
            self.assertTrue(answer.startswith(b"HTTP/1.1 200 "), answer)
            s.sendall(b"hello")
            self.assertEqual(far[0].recv(5), b"hello")
        self.assertEqual(seen, [(PUBLIC4, 443)])
        far[0].close()

    def test_tunnels_at_once_are_capped(self):
        self.relay()
        with mock.patch.object(egress, "MAX_TUNNELS", 1):
            first, answer = self.connect(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
            self.assertTrue(answer.startswith(b"HTTP/1.1 200 "), answer)
            _, answer = self.connect(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
            self.assertTrue(answer.startswith(b"HTTP/1.1 503 "), answer)

    def test_the_socket_is_this_users_alone_replaces_what_was_there_and_goes_with_the_relay(self):
        os.symlink("/etc/hosts", self.path)  # what an instance could have left in its state folder
        r = self.relay()
        st = os.lstat(self.path)
        self.assertTrue(stat.S_ISSOCK(st.st_mode))
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
        self.assertTrue(Path("/etc/hosts").exists())
        r.stop()
        self.assertFalse(os.path.lexists(self.path))

    def test_the_sockets_mode_is_never_set_through_a_link(self):
        calls = []
        real = os.chmod

        def chmod(path, mode, *, dir_fd=None, follow_symlinks=True):
            calls.append(follow_symlinks)
            return real(path, mode, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
        with mock.patch.object(egress.os, "chmod", chmod):
            self.relay()
        self.assertNotIn(True, calls)
        self.assertEqual(stat.S_IMODE(os.lstat(self.path).st_mode), 0o600)
        if sys.platform == "linux":
            self.assertEqual(calls, [])  # set on the socket before bind, not through the path at all

    def test_stop_ends_open_tunnels(self):
        r = self.relay()
        s, answer = self.connect(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
        self.assertTrue(answer.startswith(b"HTTP/1.1 200 "), answer)
        r.stop()
        self.assertEqual(s.recv(4096), b"")

    def test_a_path_too_long_for_a_socket_is_refused(self):
        with self.assertRaises(OSError):
            egress.Relay((HOST,), None).start(str(self.dir / ("x" * 120)))


class NobodyThere(unittest.TestCase):
    """The other end of a connection is gone, and nobody said so: a computer that slept hears nothing of what was said meanwhile."""

    def test_this_system_asks_a_silent_other_end_whether_it_is_still_there(self):
        with socket.create_server(("127.0.0.1", 0)) as server, socket.create_connection(server.getsockname()) as s:
            self.assertIs(egress.watched(s), s)
            after = getattr(socket, "TCP_KEEPIDLE", None) or socket.TCP_KEEPALIVE
            self.assertTrue(s.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE))
            self.assertEqual([s.getsockopt(socket.IPPROTO_TCP, x) for x in (after, socket.TCP_KEEPINTVL, socket.TCP_KEEPCNT)], [15, 15, 9])

    def test_a_connection_that_is_over_already_is_left_to_who_reads_it(self):
        s = socket.socket()
        s.close()
        self.assertIs(egress.watched(s), s)

    def test_neither_the_gateway_nor_the_relay_waits_for_it(self):
        alone = ["unshare", "--user", "--map-root-user", "--net"]
        if sys.platform != "linux" or subprocess.run([*alone, "ip", "link", "set", "lo", "up"], capture_output=True).returncode:
            self.skipTest("this system gives a test no network of its own")
        r = subprocess.run([*alone, sys.executable, "-B", "-m", "tests.dead_end"], cwd=Path(__file__).parent.parent, capture_output=True,
                           text=True, timeout=120)
        gave_up = json.loads(r.stdout or "null")
        self.assertEqual(gave_up and [x for x, seconds in gave_up.items() if seconds is None], [], (gave_up, r.stderr[-2000:]))


class Boot(unittest.TestCase):
    """agents.EGRESS_BOOT, outside any sandbox: the program behind it gets its stdin and the handed-over pipe, and its
    proxy port reaches the relay. agents.GATEWAY_BOOT (OpenCode's) still gives its program neither."""

    CHILD = ("import os, socket, sys\n"
             "fd = int(os.environ['TOKEN_FD'])\n"
             "print('stdin:' + sys.stdin.read())\n"
             "print('pipe:' + os.read(fd, 100).decode())\n"
             "s = socket.create_connection(('127.0.0.1', int(sys.argv[1])))\n"
             "s.sendall(b'CONNECT api.example.com:443 HTTP/1.1\\r\\n\\r\\n')\n"
             "print('relay:' + s.recv(100).decode().splitlines()[0])\n")

    def run_boot(self, boot: str):
        d = Path(tempfile.mkdtemp(prefix="eg-"))
        self.addCleanup(shutil.rmtree, d, True)
        proxy = FakeProxy()
        self.addCleanup(proxy.close)
        relay = egress.Relay((HOST,), proxy.address, resolve=lambda *a, **k: infos(PUBLIC4))
        relay.start(str(d / "egress.sock"))
        self.addCleanup(relay.stop)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        r, w = os.pipe()
        os.write(w, b"not-a-real-token")
        os.close(w)
        try:
            return subprocess.run([sys.executable, "-I", "-c", boot, str(d / "egress.sock"), str(port),
                                   sys.executable, "-I", "-c", self.CHILD, str(port)],
                                  input="the prompt", capture_output=True, text=True, timeout=30, pass_fds=(r,),
                                  env={"TOKEN_FD": str(r), "PATH": "/usr/bin:/bin"})
        finally:
            os.close(r)

    def test_the_program_gets_its_stdin_its_pipe_and_the_relay(self):
        p = self.run_boot(agents.EGRESS_BOOT)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.splitlines(), ["stdin:the prompt", "pipe:not-a-real-token",
                                                 "relay:HTTP/1.1 200 Connection established"])

    def says(self, path: Path, words: str) -> str:
        """A socket at path that says words to who joins it, and a free port to join it at."""
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(path))
        server.listen()

        def answer() -> None:
            with server.accept()[0] as client:
                client.sendall(words.encode())
        threading.Thread(target=answer, daemon=True).start()
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            return str(free.getsockname()[1])

    def test_it_stands_before_the_boot_of_a_model_gateway_too(self):
        """OpenCode and Cursor start behind a boot already. With packages this one stands before theirs: each port leads to its
        own socket, and the program gets its stdin as before."""
        child = ("import socket, sys\n"
                 "print([socket.create_connection(('127.0.0.1', int(p))).recv(99).decode() for p in sys.argv[1:]], sys.stdin.read())")
        for program, boot, stdin in (("cursor", agents.EGRESS_BOOT, "the prompt"), ("opencode", agents.GATEWAY_BOOT, "")):
            with self.subTest(program):
                d = Path(tempfile.mkdtemp(prefix="eg-"))
                self.addCleanup(shutil.rmtree, d, True)
                packages, model = self.says(d / "egress", "the registry"), self.says(d / "gateway", "the model")
                p = subprocess.run([sys.executable, "-I", "-c", agents.EGRESS_BOOT, str(d / "egress"), packages,
                                    sys.executable, "-I", "-c", boot, str(d / "gateway"), model,
                                    sys.executable, "-I", "-c", child, packages, model],
                                   input="the prompt", capture_output=True, text=True, timeout=30)
                self.assertEqual(p.stdout, f"['the registry', 'the model'] {stdin}\n", p.stderr)

    def test_the_gateway_boot_still_gives_its_program_neither(self):
        p = self.run_boot(agents.GATEWAY_BOOT)
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("the prompt", p.stdout)
        self.assertNotIn("not-a-real-token", p.stdout)

    def test_only_the_start_of_the_program_differs_from_the_gateway_boot(self):
        changed = [(a, b) for a, b in zip(agents.GATEWAY_BOOT.splitlines(), agents.EGRESS_BOOT.splitlines()) if a != b]
        self.assertEqual(changed, [("code = subprocess.Popen(command, stdin=subprocess.DEVNULL).wait()",
                                    "code = subprocess.Popen(command, close_fds=False).wait()")])


class Plumbing(unittest.TestCase):
    """launcher and agents: a way out only on Linux, only for a program with hosts, and only to those hosts."""

    def setUp(self) -> None:
        self.dir = Path(os.path.realpath(tempfile.mkdtemp(prefix="eg-")))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.inst = launcher.Instance("implementer", self.dir / "a", self.dir / "s", keychain=False)
        (self.dir / "a" / "impl").mkdir(parents=True)
        (self.dir / "s").mkdir()

    def linux(self):
        return mock.patch.object(launcher, "SYSTEM", "linux")

    def test_only_on_linux(self):
        launch = launcher.Launch(("x",))
        with mock.patch.object(launcher, "SYSTEM", "darwin"):
            self.assertIs(agents.through_egress(self.inst, launch), launch)
            with self.assertRaises(ValueError):
                launcher._checked(self.inst, launcher.Launch(("x",), egress=True))
        with self.linux():
            out = agents.through_egress(self.inst, launch)
            python = launcher.python()
        self.assertTrue(out.egress)
        self.assertEqual(out.argv, (python, "-I", "-c", agents.EGRESS_BOOT,
                                    str(self.dir / "s" / launcher.EGRESS_SOCKET), str(launcher.EGRESS_PORT), "x"))

    def test_only_for_a_program_with_hosts(self):
        with self.linux():
            launcher._checked(self.inst, launcher.Launch(("x",), egress=True))
            for program in (p for p in supply.PROGRAMS if not supply.program(p).egress):
                with self.subTest(program), self.assertRaises(ValueError):
                    launcher._checked(launcher.Instance("implementer", self.dir / "a", self.dir / "s", program=program),
                                      launcher.Launch(("x",), egress=True))

    def test_the_hosts_are_one_table_and_the_real_program_alone_has_any(self):
        self.assertEqual({p.name: p.egress for p in supply.PROGRAMS.values() if p.egress},
                         {"claude-code": ("api.anthropic.com",)})

    def test_the_environment_names_the_boots_port_and_no_real_proxy(self):
        net = launcher.Network(said=True, proxy=launcher.Proxy("http://127.0.0.1:7890", "127.0.0.1", 7890))
        with self.linux(), mock.patch.object(launcher, "_network", net):
            way_out = launcher.build_env(self.inst, launcher.Launch(("x",), egress=True))
            plain = launcher.build_env(self.inst, launcher.Launch(("x",)))
        self.assertEqual(way_out["HTTPS_PROXY"], f"http://127.0.0.1:{launcher.EGRESS_PORT}")
        self.assertEqual(way_out["HTTP_PROXY"], f"http://127.0.0.1:{launcher.EGRESS_PORT}")
        self.assertNotIn("7890", " ".join(way_out.values()))
        self.assertFalse([k for k in plain if "PROXY" in k.upper()])

    def test_serving_opens_the_programs_hosts_through_the_configured_proxy_and_cleans_up(self):
        net = launcher.Network(said=True, proxy=launcher.Proxy("http://127.0.0.1:7890", "127.0.0.1", 7890))
        sock = self.dir / "s" / launcher.EGRESS_SOCKET
        with self.linux(), mock.patch.object(launcher, "_network", net):
            with launcher.serving_egress(self.inst, launcher.Launch(("x",), egress=True)) as relay:
                self.assertEqual((relay.hosts, relay.proxy), (("api.anthropic.com",), ("127.0.0.1", 7890)))
                self.assertTrue(stat.S_ISSOCK(os.lstat(sock).st_mode))
            self.assertFalse(sock.exists())
            with launcher.serving_egress(self.inst, launcher.Launch(("x",))) as relay:
                self.assertIsNone(relay)
                self.assertFalse(sock.exists())

    def test_the_hosts_a_person_named_are_open_beside_the_programs_own_and_never_the_other_way_round(self):
        """A project's tests run as no program of their own: they get what the person named and no model's address."""
        tests, call = launcher.Launch(("x",)), launcher.Launch(("x",), egress=True)
        with self.linux():
            for launch, opened in ((tests, (HOST,)), (call, ("api.anthropic.com", HOST))):
                with self.subTest(opened), \
                        launcher.serving_egress(self.inst, agents.with_packages(self.inst, launch, (HOST,))) as relay:
                    self.assertEqual(relay.hosts, opened)

    def test_packages_open_one_way_out_and_only_on_linux(self):
        launch = launcher.Launch(("x",))
        with self.linux():
            boot = [launcher.python(), "-I", "-c", agents.EGRESS_BOOT, str(self.dir / "s" / launcher.EGRESS_SOCKET),
                    str(launcher.EGRESS_PORT)]
            self.assertEqual(agents.with_packages(self.inst, launch, ()), launch, "no host is named: nothing opens")
            self.assertEqual(list(agents.with_packages(self.inst, launch, (HOST,)).argv), [*boot, "x"])
            own = agents.through_egress(self.inst, launch)
            self.assertEqual(agents.with_packages(self.inst, own, (HOST,)).argv, own.argv, "it stands behind that boot already")
        with mock.patch.object(launcher, "SYSTEM", "darwin"), self.assertRaises(ValueError):
            launcher.build_env(self.inst, launcher.Launch(("x",), packages=(HOST,)))

    def test_the_installers_find_the_way_out_and_this_machine_stays_direct(self):
        """NO_PROXY: what a program sends to its model goes to the gateway's port on 127.0.0.1, not to the relay."""
        with self.linux():
            env = launcher.build_env(self.inst, launcher.Launch(("x",), packages=(HOST,)))
        way_out = f"http://127.0.0.1:{launcher.EGRESS_PORT}"
        self.assertEqual({k: v for k, v in env.items() if "PROXY" in k}, {
            "HTTPS_PROXY": way_out, "HTTP_PROXY": way_out, "NO_PROXY": "localhost,127.0.0.1,::1",
            "YARN_HTTPS_PROXY": way_out, "YARN_HTTP_PROXY": way_out})
        self.assertFalse([k for k in env if "CLAUDE" in k], "a project's test is no Claude Code")


if __name__ == "__main__":
    unittest.main()
