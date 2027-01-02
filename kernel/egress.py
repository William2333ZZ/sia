"""The way out of the Linux sandbox for a program that needs the internet (protected Kernel; ADR-0039).

The Linux sandbox has no network (launcher.bwrap_base: --unshare-all). A launch that has a way out (launcher.Launch.egress)
runs inside its sandbox behind a small boot (agents.EGRESS_BOOT) that listens on 127.0.0.1:<port> there and joins each
connection to a unix socket in the instance's state directory; the program gets HTTPS_PROXY=http://127.0.0.1:<port>.
A Relay serves that socket from outside the sandbox for the length of one start, and does one thing:

    CONNECT <host>:443    for a host that this start may reach, compared by name

Such a host is one of the program's own (supply.Program.egress), or one that a person named for the packages of the project
that the start works for (projects.packages, ADR-0047).

It resolves the name itself and refuses it when any address it resolves to is not on the public internet (loopback,
private, link-local, shared, reserved, multicast; for IPv6 anything outside global unicast 2000::/3, so also every form
that carries an IPv4 address, site-local and NAT64, and a 6to4 address whose IPv4 is not public). Then it opens
TCP to one of those addresses on port 443: directly, or through the HTTP proxy the Kernel config names, which it asks
for that address (CONNECT <address>:443), never for a name. Then it copies bytes both ways and reads none of them: the
program's TLS runs end to end, so the relay never sees a token or a reply, and never follows a redirect (a redirect to
another host is another CONNECT, refused unless that host is listed too).

Everything else is refused with an HTTP error and the connection closed: another method, an address or another name,
another port, a request head over MAX_HEAD bytes or not all there within HEAD_SECONDS, more than MAX_TUNNELS at once.

Only the standard library; it imports nothing from the Kernel. The decisions (target, public) are pure functions.
"""

from __future__ import annotations

import contextlib
import ipaddress
import os
import re
import selectors
import socket
import socketserver
import stat
import sys
import threading
import time
from typing import Callable

PORT = 443
MAX_HEAD = 8192
HEAD_SECONDS = 10  # for the whole request head, however it is sent: a deadline, not a limit on each read
CONNECT_SECONDS = 15
IDLE_SECONDS = 600  # a tunnel that carries no byte either way for this long is closed
# Seconds without a byte from the other end until the system asks whether it is still there, seconds between two such
# questions, and how many without an answer end the connection. Go's programs do the same by default.
ASKS_AFTER, ASKS_AGAIN, ASKS = 15, 15, 9
MAX_TUNNELS = 64
LONGEST_PATH = 100  # bytes: a unix socket's path must fit in sockaddr_un on both systems
MOST_NAMES = 10  # hosts kept in Relay.missed, for a text that a person reads
# Why a start did not reach a host: nobody listed it, it asked for another port, the name leads to this computer or its local
# network, the name has no address, the machine's proxy did not connect, or without one the host itself did not answer.
UNLISTED, OTHER_PORT, LOCAL, UNKNOWN, PROXY, SILENT = "unlisted", "other port", "local", "unknown", "proxy", "silent"
# A host name as DNS writes it, in lower case: dotted labels of letters, digits and hyphens, no trailing dot. An IP
# address never matches (its last label is digits), so a program cannot name an address.
NAME = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
_REQUEST = re.compile(rb"CONNECT ([!-~]{1,300}) HTTP/1\.[01]")
_PROXY_ANSWER = re.compile(rb"HTTP/1\.[01] 200(?: [ -~]*)?")
# The only IPv6 addresses opened: global unicast. Outside it are the forms that carry an IPv4 address (::/96, the
# mapped and translated ::ffff forms, NAT64), site-local fec0::/10, unique-local, link-local and multicast.
_UNICAST6 = ipaddress.ip_network("2000::/3")
_REASONS = {400: "Bad Request", 403: "Forbidden", 405: "Method Not Allowed", 408: "Request Timeout",
            431: "Request Header Fields Too Large", 502: "Bad Gateway", 503: "Service Unavailable"}


class Refused(Exception):
    """What the relay answers instead of a tunnel: an HTTP status and why, in plain words. host and missed: what Relay.missed
    keeps of it, when the request named a host."""

    def __init__(self, status: int, why: str, host: str = "", missed: str = "") -> None:
        super().__init__(why)
        self.status, self.why, self.host, self.missed = status, why, host, missed


def target(head: bytes, hosts: tuple[str, ...]) -> str:
    """The host a request head asks for, when its first line is CONNECT <host>:443 for a host in hosts (by name, in
    lower case). Raises Refused otherwise."""
    m = _REQUEST.fullmatch(head.split(b"\r\n", 1)[0])
    if not m:
        raise Refused(405, "the relay only opens CONNECT <host>:443")
    host, sep, port = m[1].decode("ascii").lower().rpartition(":")
    if not sep or port != str(PORT):
        raise Refused(403, f"the relay only opens port {PORT}", host if NAME.fullmatch(host) else "", OTHER_PORT)
    if not NAME.fullmatch(host):
        raise Refused(403, f"{host[:100]} is not the name of a host")
    if host not in hosts:
        raise Refused(403, f"{host[:100]} is not a host this program may reach", host, UNLISTED)
    return host


def _global(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.version == 6:
        if ip not in _UNICAST6:
            return False
        if ip.sixtofour is not None and not _global(ip.sixtofour):  # 6to4 is inside 2000::/3
            return False
    return ip.is_global and not ip.is_multicast


def public(host: str, infos: list) -> list[str]:
    """The addresses getaddrinfo gave for host, when every one of them is on the public internet. Raises Refused when
    one is not (a name that resolves to this machine or a local network is never opened), or when there are none."""
    out = []
    for info in infos:
        text = str(info[4][0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(text)
        except ValueError:
            raise Refused(502, f"{host} resolves to something that is no address") from None
        if not _global(ip):
            raise Refused(403, f"{host} resolves to {ip}, which is not on the public internet", host, LOCAL)
        if str(ip) not in out:
            out.append(str(ip))
    if not out:
        raise Refused(502, f"{host} resolves to no address", host, UNKNOWN)
    return out


def _head(sock: socket.socket, seconds: float) -> tuple[bytes, bytes]:
    """Read up to the end of an HTTP head, all of it within seconds: (the head, what came after it). Raises Refused
    when it is too long, late, or the connection ends first."""
    deadline = time.monotonic() + seconds
    data = b""
    while b"\r\n\r\n" not in data:
        if len(data) > MAX_HEAD:
            raise Refused(431, "the request head is too long")
        left = deadline - time.monotonic()
        if left <= 0:
            raise Refused(408, f"the request head did not come within {seconds:g} seconds")
        sock.settimeout(left)
        try:
            chunk = sock.recv(4096)
        except TimeoutError:
            raise Refused(408, f"the request head did not come within {seconds:g} seconds") from None
        if not chunk:
            raise Refused(400, "the connection ended before the request head did")
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    if len(head) > MAX_HEAD:
        raise Refused(431, "the request head is too long")
    return head, rest


def watched(sock: socket.socket) -> socket.socket:
    """Have the system end sock when its other end is gone, also while nothing is sent. A computer that slept or changed its
    network hears nothing of that, and would else wait for an answer that never comes."""
    after = socket.TCP_KEEPIDLE if hasattr(socket, "TCP_KEEPIDLE") else socket.TCP_KEEPALIVE  # the same, as macOS calls it
    with contextlib.suppress(OSError):  # it is over already: whoever reads it next hears so
        for option, n in ((after, ASKS_AFTER), (socket.TCP_KEEPINTVL, ASKS_AGAIN), (socket.TCP_KEEPCNT, ASKS)):
            sock.setsockopt(socket.IPPROTO_TCP, option, n)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    return sock


def _authority(address: str) -> str:
    return f"[{address}]:{PORT}" if ":" in address else f"{address}:{PORT}"


def _reply(sock: socket.socket, status: int, why: str) -> None:
    body = (why + "\n").encode()
    try:
        sock.sendall(f"HTTP/1.1 {status} {_REASONS.get(status, 'Refused')}\r\nContent-Type: text/plain\r\n"
                     f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
    except OSError:
        pass


def _splice(a: socket.socket, b: socket.socket) -> None:
    """Copy bytes both ways until both sides have ended, or nothing has moved either way for IDLE_SECONDS."""
    peer = {a: b, b: a}
    reading = {a, b}
    with selectors.DefaultSelector() as sel:
        for s in reading:
            s.settimeout(IDLE_SECONDS)  # a peer that stops reading cannot hold a send forever
            sel.register(s, selectors.EVENT_READ)
        while reading:
            ready = sel.select(IDLE_SECONDS)
            if not ready:
                return
            for key, _ in ready:
                s = key.fileobj
                data = s.recv(65536)
                if data:
                    peer[s].sendall(data)
                    continue
                reading.discard(s)
                sel.unregister(s)
                try:
                    peer[s].shutdown(socket.SHUT_WR)
                except OSError:
                    pass


class Relay:
    """The egress relay of one start: the hosts its program may reach, and the HTTP proxy this machine goes out
    through ((host, port), or None to connect directly). resolve is socket.getaddrinfo; tests give their own."""

    def __init__(self, hosts: tuple[str, ...], proxy: tuple[str, int] | None,
                 resolve: Callable[..., list] = socket.getaddrinfo) -> None:
        self.hosts, self.proxy, self.resolve = tuple(h.lower() for h in hosts), proxy, resolve
        self.server: _Server | None = None
        self._lock = threading.Lock()
        self._open: set[socket.socket] = set()
        self.tunnels = 0
        self.refused = 0  # connections refused during this start: a count, for the record of the call
        self.missed: dict[str, str] = {}  # the first MOST_NAMES hosts asked for and not reached, each with the reason

    def serve(self, client: socket.socket) -> None:
        """Answer one connection from inside the sandbox: a tunnel to an allowed host, or a refusal."""
        with self._lock:
            full = self.tunnels >= MAX_TUNNELS
            if full:
                self.refused += 1
            else:
                self.tunnels += 1
                self._open.add(client)
        if full:
            _reply(client, 503, "too many connections at once")
            return
        up = None
        try:
            head, early = _head(client, HEAD_SECONDS)
            host = target(head, self.hosts)
            up, extra = self._open_to(host, public(host, self._resolved(host)))
            with self._lock:
                self._open.add(up)
                if self.missed.get(host) != OTHER_PORT:  # it answers now, and an installer asks more than once
                    self.missed.pop(host, None)
            client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n" + extra)
            if early:
                up.sendall(early)
            _splice(client, up)
        except Refused as e:
            with self._lock:
                self.refused += 1
                if e.host and len(self.missed) < MOST_NAMES:
                    self.missed.setdefault(e.host, e.missed)
            _reply(client, e.status, e.why)
        except OSError:
            pass
        finally:
            with self._lock:
                self.tunnels -= 1
                self._open.discard(client)
                self._open.discard(up)
            if up is not None:
                up.close()

    def _resolved(self, host: str) -> list:
        """What getaddrinfo gives for host; nothing when nobody knows that name."""
        try:
            return self.resolve(host, PORT, type=socket.SOCK_STREAM)
        except OSError:
            return []

    def _open_to(self, host: str, addresses: list[str]) -> tuple[socket.socket, bytes]:
        """A connection to one of addresses on port 443, and any bytes the proxy sent past its answer."""
        if self.proxy is None:
            for address in addresses:
                try:
                    return watched(socket.create_connection((address, PORT), timeout=CONNECT_SECONDS)), b""
                except OSError:
                    continue
            raise Refused(502, f"could not connect to {host}", host, SILENT)
        try:
            up = watched(socket.create_connection(self.proxy, timeout=CONNECT_SECONDS))
        except OSError:
            raise Refused(502, "could not connect to this machine's proxy", host, PROXY) from None
        try:
            authority = _authority(addresses[0])
            up.sendall(f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n".encode())
            try:
                answer, extra = _head(up, CONNECT_SECONDS)
            except Refused:
                raise Refused(502, "this machine's proxy gave no usable answer in time", host, PROXY) from None
            if not _PROXY_ANSWER.fullmatch(answer.split(b"\r\n", 1)[0]):
                raise Refused(502, f"this machine's proxy would not connect to {host}", host, PROXY)
        except Refused:
            up.close()
            raise
        except OSError:
            up.close()
            raise Refused(502, "this machine's proxy closed the connection", host, PROXY) from None
        return up, extra

    def start(self, path: str) -> None:
        """Serve the unix socket at path, readable and writable by this user only. Whatever an earlier start left at
        path (a socket, or a link an instance put there) is removed first; a directory there makes the start fail.
        The mode is never set through the path, which could be a link by then: on Linux the socket gets it before
        bind (_Server.server_bind); elsewhere (tests on macOS) through the path without following a link."""
        if len(os.fsencode(path)) > LONGEST_PATH:
            raise OSError(f"{path} is too long for a socket ({LONGEST_PATH} bytes at most)")
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.server = _Server(path, _Request)
        try:
            if sys.platform != "linux" and stat.S_IMODE(os.lstat(path).st_mode) & 0o077:
                os.chmod(path, 0o600, follow_symlinks=False)
            st = os.lstat(path)
            if not stat.S_ISSOCK(st.st_mode) or stat.S_IMODE(st.st_mode) & 0o077:
                raise OSError(f"{path} is not a socket of this user alone")
        except BaseException:
            self.server.server_close()
            self.server = None
            raise
        self.server.relay = self
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def stop(self) -> None:
        """Stop serving and end every tunnel still open."""
        if self.server is None:
            return
        self.server.shutdown()
        self.server.server_close()
        with self._lock:
            still = list(self._open)
        for s in still:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        try:
            os.unlink(self.server.server_address)
        except OSError:
            pass


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    block_on_close = False
    request_queue_size = 64
    relay: Relay

    def server_bind(self) -> None:
        if sys.platform == "linux":  # bind gives the file the socket's own mode (less the umask): 0600 from the start
            os.fchmod(self.socket.fileno(), 0o600)
        super().server_bind()

    def handle_error(self, request, client_address) -> None:  # nothing of a connection goes to the Kernel's output
        pass


class _Request(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.server.relay.serve(self.request)
