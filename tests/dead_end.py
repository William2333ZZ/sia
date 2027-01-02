"""A connection whose other end is gone without a word, as a computer has it that slept or changed its network. For
tests.test_egress, on Linux, in a network of its own:

    unshare --user --map-root-user --net python3 -m tests.dead_end

A model service takes a request and says nothing. A proxy joins a tunnel of the egress relay, and nothing comes through it.
Then the network goes away, both end meanwhile, and the network comes back. Prints for each of the two connections how many
seconds later SIA gave it up, or null when it still waited in the end."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from kernel import agents, egress
from tests import model_service, test_egress

LONGEST = 20  # seconds. With the questions that main sets it takes about two


def network(how: str) -> None:
    subprocess.run(["ip", "link", "set", "lo", how], check=True)


def until(what) -> None:
    end = time.monotonic() + LONGEST
    while not what():
        if time.monotonic() > end:
            raise TimeoutError
        time.sleep(0.05)


def joined(port: int) -> int:
    """How many connections the program at port has on its side, those included that it left without a goodbye that was heard."""
    rows = [line.split() for line in Path("/proc/net/tcp").read_text().splitlines()[1:]]
    return sum(int(row[1].split(":")[1], 16) == port and row[3] != "0A" for row in rows)  # 0A: it listens there


def both_ends(certificate: str) -> None:
    service, proxy = model_service.Service(certificate=Path(certificate)), test_egress.FakeProxy()
    service.closed[model_service.MODEL] = None  # no word at all
    print(service.server.server_port, proxy.address[1], flush=True)
    threading.Event().wait()


def ask(d: Path, port: int) -> None:
    """One request by the gateway of a model, as an agent's program makes it."""
    key = d / "key"
    key.write_text(model_service.KEY + "\n")
    key.chmod(0o600)
    settings = agents.Cursor(f"https://127.0.0.1:{port}/v1", key, dict.fromkeys(("per_call", "per_run", "per_day"), 10**6),
                             model_service.MODEL)
    gateway = agents.Gateway(settings, d / "kernel", "a-1", "implementer", model_service.MODEL)
    asked = {"model": model_service.MODEL, "messages": [{"role": "user", "content": "Are you there?"}]}
    gateway.handle("POST", "/chat/completions", json.dumps(asked).encode(), gateway.upstream)


def tunnel(d: Path, port: int) -> None:
    """One connection of a program in the sandbox, by the relay."""
    relay = egress.Relay((test_egress.HOST,), ("127.0.0.1", port), resolve=lambda *_, **__: test_egress.infos(test_egress.PUBLIC4))
    relay.start(str(d / "relay"))
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(str(d / "relay"))
        s.sendall(f"CONNECT {test_egress.HOST}:443 HTTP/1.1\r\n\r\n".encode())
        while s.recv(4096):  # first the relay's yes, and then nothing until the tunnel ends
            pass


def main() -> None:
    network("up")
    Path("/proc/sys/net/ipv4/tcp_orphan_retries").write_text("1")  # who ends says so for a second, and not for a minute
    egress.ASKS_AFTER, egress.ASKS_AGAIN, egress.ASKS = 1, 1, 2
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        d = Path(tmp)
        os.environ["SSL_CERT_FILE"] = str(d / "certificate")
        model_service.certify(d / "certificate")
        there = subprocess.Popen([sys.executable, "-B", "-m", "tests.dead_end", str(d / "certificate")], stdout=subprocess.PIPE, text=True)
        ports = [int(x) for x in there.stdout.readline().split()]
        gave_up = {}

        def note(name: str, way, port: int) -> None:
            way(d, port)
            gave_up[name] = time.monotonic()
        ways = [threading.Thread(target=note, args=(way.__name__, way, port), daemon=True) for way, port in zip((ask, tunnel), ports)]
        for way in ways:
            way.start()
        until(lambda: all(map(joined, ports)))
        time.sleep(1)  # the request went out, and the relay said yes
        network("down")
        there.kill()
        there.wait()
        until(lambda: not any(map(joined, ports)))
        network("up")
        back = time.monotonic()
        for way in ways:
            way.join(max(0, back + LONGEST - time.monotonic()))
        print(json.dumps({way.__name__: round(gave_up[way.__name__] - back, 1) if way.__name__ in gave_up else None for way in (ask, tunnel)}))
        sys.stdout.flush()
        os._exit(0)  # a thread may still wait


if __name__ == "__main__":
    both_ends(sys.argv[1]) if sys.argv[1:] else main()
