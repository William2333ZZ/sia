"""A model service on this machine and an agent program that works with it, for tests: never the real ones.

The service knows one key and one model. The program is a script that does what the Kernel asks of the real one: it reads
its config.toml and its prompt, asks the model through the Kernel's gateway and prints the answer. An answer that begins with
.sia/ is a file for it to write: its name and, after a space, its text.
"""

from __future__ import annotations

import json
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KEY, MODEL = "zz-a-made-up-key-0123456789", "stand-in-1"
# For a process of its own: the Kernel's gateway speaks https and nothing else, and this service speaks plain http.
PLAIN_HTTP = """import http.client
http.client.HTTPSConnection = lambda host, port, timeout, context: http.client.HTTPConnection(host, port, timeout=timeout)
"""
PROGRAM = f"""#!{sys.executable}
import json, os, re, sys, urllib.request
if "--version" in sys.argv:
    sys.exit(print("stand-in 0.0.0"))
config = open(os.path.join(os.environ["GROK_HOME"], "config.toml")).read()
said = dict(re.findall(r'^(model|base_url|api_key) = "(.*)"$', config, re.M))
body = json.dumps({{"model": said["model"], "messages": [{{"role": "user", "content": sys.stdin.read()}}]}}).encode()
asked = urllib.request.Request(said["base_url"] + "/chat/completions", body, {{"Authorization": "Bearer " + said["api_key"]}})
try:
    answer = json.load(urllib.request.urlopen(asked))["choices"][0]["message"]["content"]
except OSError as e:
    sys.exit(f"Error: the model cannot be reached: {{e}}")
if answer.startswith(".sia/"):
    name, text = answer.split(" ", 1)
    os.makedirs(".sia", exist_ok=True)
    print(text, file=open(name, "w"))
session = "019b0c4e-0000-7000-8000-000000000001"
print(json.dumps({{"type": "system", "subtype": "init", "session_id": session}}))
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "result": answer, "session_id": session}}))
"""


class Service:
    """Its answers. asked: what each request it served was, as (model, the last message). broken: what it answers instead,
    as (status, body). points: where a redirect says to go."""

    def __init__(self, test=None, certificate: Path | None = None) -> None:
        """test: ends with it. certificate: speaks https with that one (made by certify), else plain http."""
        self.asked, self.broken, self.points = [], None, ""
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status, said = service.answer(self.path, self.headers.get("Authorization", ""), body)
                said = said.encode() if isinstance(said, str) else json.dumps(said).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(said)))
                if service.points:
                    self.send_header("Location", service.points)
                self.end_headers()
                self.wfile.write(said)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if certificate:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate)
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        if test:
            test.addCleanup(self.server.server_close)
            test.addCleanup(self.server.shutdown)
        self.address = f"https://127.0.0.1:{self.server.server_port}/v1"

    def answer(self, path: str, login: str, body: dict) -> tuple[int, dict | str]:
        if self.broken:
            return self.broken
        if path != "/v1/chat/completions":
            return 404, "<html>no such page</html>"
        if login != f"Bearer {KEY}":  # as some services do, it says part of the key back
            return 401, {"error": {"message": f"Incorrect API key provided: {login[7:19]}***"}}
        if body["model"] != MODEL:
            return 404, {"error": {"code": "model_not_found", "message": f"The model {body['model']} does not exist"}}
        self.asked.append((body["model"], body["messages"][-1]["content"]))
        return 200, {"choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
                     "usage": {"prompt_tokens": 12, "completion_tokens": 1, "total_tokens": 13}}


def certify(file: Path) -> None:
    """A certificate for 127.0.0.1 and its private key, in one file. SSL_CERT_FILE makes a process trust it."""
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", str(file) + ".key",
                    "-out", str(file), "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-addext", "keyUsage=critical,digitalSignature,keyCertSign"], check=True, capture_output=True)
    with open(file, "a") as f:
        f.write(Path(str(file) + ".key").read_text())


def install(person: Path) -> Path:
    """The program where its installer puts it in that home folder."""
    program = person / ".local" / "bin" / "agent-host"
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(PROGRAM)
    program.chmod(0o755)
    return program
