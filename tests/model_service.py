"""A model service on this machine and the agent programs that work with it, for tests: never the real ones.

The service knows one key and one model. Asked as Google's Gemini service is, it answers as that one does. The programs are
scripts that do what the Kernel asks of the real ones. PROGRAM stands in for Cursor: it reads its config.toml and its prompt,
asks the model through the Kernel's gateway and prints the answer. An answer that begins with .sia/ is a file for it to write:
its name and, after a space, its text. AGY stands in for Google's Antigravity and does what version 1.6.6 was seen to do: it knows
some models only, starts the tool servers that it finds, does what the model calls for until the model answers with a text alone,
asks again when an answer breaks off, gives up when its replies grow too long, and reports to Google where a proxy lets it out.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from kernel import supply

# The programs that this machine may really have are not for a test: with this PATH only the stand-ins in the person's home are found.
WITHOUT_THEM = os.pathsep.join(d for d in os.environ["PATH"].split(os.pathsep) if not any(
    os.path.exists(os.path.join(d, p.command)) for p in supply.PROGRAMS.values() if p.command))
KEY, MODEL, GEMINI = "zz-a-made-up-key-0123456789", "stand-in-1", "gemini-4-hydrogen"
NEWER = "gemini-helium"  # Google's service has it too, and its program does not know it
PREVIEW = "gemini-3.1-pro-preview"  # Google's service has this one too, and its program calls it gemini-3.1-pro
FLASH = "gemini-3.8-flash"  # and this one, by the same name
# For a process of its own: the Kernel's gateway speaks https and nothing else, and this service speaks plain http. No test
# reaches Google: GOOGLE names the host and port of a service here that stands in for it.
PLAIN_HTTP = """import http.client, os
def plain(host, port, timeout, context):
    if host.endswith(".googleapis.com"):
        host, _, port = os.environ["GOOGLE"].partition(":")
    return http.client.HTTPConnection(host, int(port), timeout=timeout)
http.client.HTTPSConnection = plain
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


AGY = f"""#!{sys.executable}
import http.client, json, os, re, socket, subprocess, sys, urllib.error, urllib.request
if "--version" in sys.argv:
    sys.exit(print("1.6.6"))
given, home, env = dict(zip(sys.argv, sys.argv[1:])), os.path.expanduser("~/.gemini/"), os.environ
settings = json.load(open(home + "antigravity-cli/settings.json"))
if settings["modelProvider"] != "gemini" or not env["GEMINI_API_KEY"] or given["--input-format"] != "stream-json":
    sys.exit("authentication required")
model, talk = given["--model"], given.get("--conversation", "5f0c8a52-7b1e-4c7d-9a3e-2f6b1d4e8c90")
kept = home + f"antigravity-cli/conversations/{{talk}}.db"
if "--conversation" in given and not os.path.exists(kept):
    sys.exit(f'conversation "{{talk}}" not found')

def say(event, **more):
    print(json.dumps({{"event": event, **more}}, separators=(",", ":")), flush=True)

known = [f"{{x}} ({{level}})" for x in ("Gemini 4 Neon", "Gemini 4 Hydrogen", "Gemini 3.8 Flash", "Gemini 3.1 Pro") for level in ("High", "Low")]
name, level = re.fullmatch("(.+?)(-(?:low|medium|high|xhigh))?", model).groups()
if name + (level or "-high") not in [x.lower().strip(")").replace(" (", "-").replace(" ", "-") for x in known]:
    why = f'invalid model selection (--model "{{model}}" --effort ""): model {{model}} is not recognized as a known model or custom model in settings'
    why = "\\n".join([why, "Available models:", *(f"  {{x}}" for x in known)])
    say("result", result={{"conversation_id": "", "status": "ERROR", "response": "", "error": why}})
    sys.exit("error: " + why)
way_out = env.get("HTTPS_PROXY", "").rpartition("/")[2].partition(":")
try:
    with socket.create_connection((way_out[0], int(way_out[2])), 2) as s:
        s.sendall(b"CONNECT play.googleapis.com:443 HTTP/1.1\\r\\n\\r\\n")
except (OSError, ValueError):
    pass
contents, steps, words, too_long = json.load(open(kept)) if "--conversation" in given else [], 0, [], 0

def step(kind, state, **more):
    say("step_update", step_update={{"conversation_id": talk, "step_index": steps, "step_type": kind, "state": state, **more}})

def end(status, **more):
    say("result", result={{"conversation_id": talk, "status": status, "num_turns": 1, "usage": {{"total_tokens": 99}}, **more}})
    os.makedirs(os.path.dirname(kept), exist_ok=True)
    json.dump(contents, open(kept, "w"))
    sys.exit(0)

class Tools:
    def __init__(self, how):
        self.it = subprocess.Popen([how["command"], *how["args"]], cwd=how["cwd"], env={{**env, **how["env"]}}, stdin=-1, stdout=-1, text=True)
        self.asked = 0
        self.ask("initialize", protocolVersion="2025-06-18", capabilities={{}}, clientInfo={{"name": "antigravity", "version": "1.6.6"}})
        self.names = [x["name"] for x in self.ask("tools/list")["tools"]]
    def ask(self, method, **params):
        self.asked += 1
        self.it.stdin.write(json.dumps({{"jsonrpc": "2.0", "id": self.asked, "method": method, "params": params}}) + "\\n")
        self.it.stdin.flush()
        return json.loads(self.it.stdout.readline())["result"]

servers = {{name: Tools(how) for name, how in json.load(open(home + "config/mcp_config.json"))["mcpServers"].items()}}
tools = {{f"mcp_{{name}}_{{tool}}": (it, tool) for name, it in servers.items() for tool in it.names}}
say("init", conversation_id=talk, init={{"cwd": os.getcwd(), "tools": ["read_file", "run_command", *tools], "model": model}})
contents.append({{"role": "user", "parts": [{{"text": json.loads(sys.stdin.readline())["message"]["content"]}}]}})

def use(tool, args):
    if tool in tools:
        if "toolSummary" not in args:
            raise ValueError("invalid arguments:\\n- missing property 'toolSummary'")
        it, its = tools[tool]
        return it.ask("tools/call", name=its, arguments=args)["content"][0]["text"]
    if tool == "read_file":
        return open(args["Path"]).read()
    if tool == "edit_file":
        was = open(args["Path"]).read()
        open(args["Path"], "w").write(was.replace(args["Target"], args["Replacement"], 1))
        return "edited"
    raise ValueError("Matches user-configured deny rule." if "command(*)" in settings["permissions"]["deny"] else "no terminal")

while True:
    steps += 1
    request = urllib.request.Request(
        f"{{env['GOOGLE_GEMINI_BASE_URL']}}/v1beta/models/{{name}}{{'-preview' if name == 'gemini-3.1-pro' else ''}}:streamGenerateContent?alt=sse",
        json.dumps({{"contents": contents}}).encode(),
        {{"x-goog-api-key": env["GEMINI_API_KEY"], "Content-Type": "application/json"}})
    try:
        with urllib.request.urlopen(request) as answer:
            said = [json.loads(x[6:])["candidates"][0] for x in answer.read().splitlines() if x.startswith(b"data: ")]
    except http.client.IncompleteRead:
        step("agent_response", "ERROR")
        continue
    except urllib.error.HTTPError as e:
        no = json.load(e)["error"]
        why = f"{{no['status']}} (code {{e.code}}): {{no['message']}}"
        print("AGY_ERROR: " + json.dumps({{"short_error": why, "status": no["status"], "error_code": e.code}}), file=sys.stderr)
        end("ERROR", response="", error=why)
    if said[-1]["finishReason"] == "MAX_TOKENS":
        step("agent_response", "ERROR")
        too_long += 1
        if too_long < 5:
            continue
        end("ERROR", response="", finished_reason="error", error="agent executor error: generating and executing: A response attempt was "
            "discarded because its combined reasoning and output exceeded the output token limit\\nOutput retries exhausted after 4 attempts")
    parts = [p for x in said for p in x["content"]["parts"]]
    contents.append({{"role": "model", "parts": parts}})
    text = "".join(p.get("text", "") for p in parts)
    words += [text + "\\n"] if text else []
    step("agent_response", "DONE", **({{"text_delta": words[-1]}} if text else {{}}))
    called = [p["functionCall"] for p in parts if "functionCall" in p]
    if not called:
        end("SUCCESS", response="".join(words))
    for call in called:
        steps += 1
        about = {{"tool_name": call["name"], "tool_info": {{"name": call["name"], "parameters": call["args"]}}}}
        step("tool", "ACTIVE", **about)
        try:
            state, came = "DONE", {{"output": use(call["name"], call["args"])}}
        except ValueError as e:
            state, came = "ERROR", {{"error": str(e)}}
        step("tool", state, **about)
        contents.append({{"role": "user", "parts": [{{"functionResponse": {{"name": call["name"], "response": came}}}}]}})
"""


class Service:
    """Its answers. asked: what each request it served was, as (model, the last message). broken: what it answers instead,
    as (status, body). points: where a redirect says to go. plays: what the model answers next, one part each (for another
    service than Google's, a text each); "ok" when there is nothing more. closed: what it answers for one model instead, by the
    model's name; None: nothing at all. lists: what it says when it is asked which models it has, if not those that it has."""

    def __init__(self, test=None, certificate: Path | None = None) -> None:
        """test: ends with it. certificate: speaks https with that one (made by certify), else plain http."""
        self.asked, self.broken, self.points, self.plays, self.closed, self.lists = [], None, "", [], {}, None
        self.over = threading.Event()
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                self.reply(*service.has(self.path, self.login()))

            def do_POST(self) -> None:
                self.reply(*service.answer(self.path, self.login(), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))

            def login(self) -> str:
                return self.headers.get("Authorization") or self.headers.get("x-goog-api-key", "")

            def reply(self, status: int, said: dict | str) -> None:
                said = said.encode() if isinstance(said, str) else json.dumps(said).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if self.path.endswith("alt=sse") and status == 200 else "application/json")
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
            test.addCleanup(self.over.set)
        self.google = f"127.0.0.1:{self.server.server_port}"  # what GOOGLE is for a process that shall reach it as Google
        self.address = f"https://{self.google}/v1"

    def has(self, path: str, login: str) -> tuple[int, dict | str]:
        """Which models it has, as each of the two says it."""
        if self.broken or self.lists:
            return self.broken or self.lists
        if path == "/v1/models":
            return (200, {"object": "list", "data": [{"id": x, "object": "model"} for x in ("another-1", MODEL)]}) if login == f"Bearer {KEY}" else (
                401, {"error": {"message": "no such key"}})
        if path != "/v1beta/models?pageSize=1000":
            return 404, "<html>no such page</html>"
        if login != KEY:
            return self.bad_key()
        return 200, {"models": [{"name": f"models/{x}", "supportedGenerationMethods": [how, "countTokens"]} for x, how in (
            ("gemini-embedding-2", "embedContent"), (NEWER, "generateContent"), (FLASH, "generateContent"), (GEMINI, "generateContent"),
            (PREVIEW, "generateContent"))]}

    def answer(self, path: str, login: str, body: dict) -> tuple[int, dict | str]:
        if self.broken:
            return self.broken
        if (model := body.get("model") or path.rpartition("/")[2].partition(":")[0]) in self.closed:
            return self.closed[model] or (self.over.wait() and (503, ""))
        if asked := re.fullmatch(r"/v1beta/models/(.+):(generateContent|streamGenerateContent\?alt=sse)", path):
            status, said = self.as_google(asked[1], login, body)
            return status, f"data: {json.dumps(said)}\n\n" if status == 200 and asked[2] != "generateContent" else said
        if path != "/v1/chat/completions":
            return 404, "<html>no such page</html>"
        if login != f"Bearer {KEY}":  # as some services do, it says part of the key back
            return 401, {"error": {"message": f"Incorrect API key provided: {login[7:19]}***"}}
        if body["model"] != MODEL:
            return 404, {"error": {"code": "model_not_found", "message": f"The model {body['model']} does not exist"}}
        self.asked.append((body["model"], body["messages"][-1]["content"]))
        return 200, {"choices": [{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant", "content": self.plays.pop(0)["text"] if self.plays else "ok"}}],
                     "usage": {"prompt_tokens": 12, "completion_tokens": 1, "total_tokens": 13}}

    def bad_key(self) -> tuple[int, dict]:
        return google_says(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.", {"reason": "API_KEY_INVALID"})

    def as_google(self, model: str, key: str, body: dict) -> tuple[int, dict]:
        if key != KEY:
            return self.bad_key()
        if model not in (GEMINI, NEWER, PREVIEW, FLASH):
            return google_says(404, "NOT_FOUND", f"models/{model} is not found for API version v1beta")
        last = body["contents"][-1]["parts"][-1]
        self.asked.append((model, last["text"] if "text" in last else last["functionResponse"]["response"]["output"]))
        return 200, {"candidates": [{"content": {"role": "model", "parts": [self.plays.pop(0) if self.plays else {"text": "ok"}]}, "finishReason": "STOP"}],
                     "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 1, "totalTokenCount": 13}}


def google_says(code: int, status: str, message: str, *details: dict) -> tuple[int, dict]:
    """An error in Google's form."""
    return code, {"error": {"code": code, "message": message, "status": status, "details": list(details)}}


def certify(file: Path) -> None:
    """A certificate for 127.0.0.1 and its private key, in one file. SSL_CERT_FILE makes a process trust it."""
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", str(file) + ".key",
                    "-out", str(file), "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-addext", "keyUsage=critical,digitalSignature,keyCertSign"], check=True, capture_output=True)
    with open(file, "a") as f:
        f.write(Path(str(file) + ".key").read_text())


def install(person: Path, name: str = "cursor") -> Path:
    """The program where its installer puts it in that home folder."""
    file, text = {"cursor": ("agent-host", PROGRAM), "antigravity": ("agy", AGY)}[name]
    program = person / ".local" / "bin" / file
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(text)
    program.chmod(0o755)
    return program
