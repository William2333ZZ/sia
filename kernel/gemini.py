"""How Google's Gemini service speaks (protected Kernel): which requests SIA's gateway passes on to it, and what its answers say.

The gateway (kernel/agents.py) asks one object about every request and every answer: Chat there for a service that takes
OpenAI's requests, Gemini here for Google's own ones. Nothing here sends or keeps anything.
Google's pages: ai.google.dev/api/generate-content, /gemini-api/docs/troubleshooting and /gemini-api/docs/rate-limits.
"""

from __future__ import annotations

import json
import re

from kernel.records import once

MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")  # a model's name, which stands in the address
# What follows the colon: an answer as a stream, in the one form whose tokens can be counted on the way, or in one piece, or only a
# count.
_ASKS = re.compile(rf"/v1beta/models/(?P<model>{MODEL.pattern}):"
                   r"(?:streamGenerateContent\?alt=sse|generateContent|countTokens)")
_LEVEL = re.compile(r"-(?:low|medium|high|xhigh)$")  # how hard the model shall think, which Antigravity puts behind its name
_OTHERWISE = {"gemini-3.1-pro": "gemini-3.1-pro-preview"}  # Google's name for a model for which Antigravity (1.6.6) has another
_STATES = {403: "PERMISSION_DENIED", 429: "RESOURCE_EXHAUSTED"}  # Google's word beside a status, for what SIA itself says no to
NEW_DAY = 8 * 3600  # when Google's day begins, in seconds of the day in UTC: midnight in California, and in summer an hour before
SOON = 600  # seconds to the next try when nobody can say how long to wait


def _served(model: str) -> str:
    """Google's name for the model that Antigravity takes by this one."""
    name = _LEVEL.sub("", model)
    return _OTHERWISE.get(name, name)


def choices(listed: str, model: str) -> list[str]:
    """The names that Antigravity takes in place of this one, from its list with lines like "  Gemini 4 Hydrogen (High)": the
    models, or this model with the levels it has when only its level is wrong."""
    names = [re.sub(r"[ (]+", "-", line.strip(" )").lower()) for line in listed.splitlines()]
    return [n for n in names if _LEVEL.sub("", n) == _LEVEL.sub("", model)] or list(dict.fromkeys(_LEVEL.sub("", n) for n in names))


class Gemini:
    """Google's own requests (generateContent), which its program sends."""

    only = "SIA only passes on POST /v1beta/models/<model>:streamGenerateContent?alt=sse, :generateContent and :countTokens"
    quota_by_model = True
    listing = "/v1beta/models?pageSize=1000"  # more than it has, so that one page holds them all

    def takes(self, target: str) -> bool:
        return bool(_ASKS.fullmatch(target))

    def headers(self, key: str) -> dict:
        return {"x-goog-api-key": key}

    def sent(self, body: bytes) -> bytes:
        return body

    def asks_for(self, model: str, target: str, body: bytes) -> bool:
        return _ASKS.fullmatch(target)["model"] == _served(model)

    def refusal(self, status: int, text: str) -> dict:
        """What the gateway says in place of the service, in the form in which the program reads an error."""
        return {"error": {"code": status, "message": text, "status": _STATES.get(status, "UNAVAILABLE")}}

    def key_refused(self, status: int, body: bytes) -> bool:
        """A key that is no key comes back as HTTP 400, with the reason in the details; one that may not, as 401 or 403."""
        return status in (401, 403) or any(str(x.get("reason")).startswith("API_KEY_") for x in _details(body))

    def gone(self, status: int, body: bytes) -> bool:
        """The address holds nothing but the model's name, so nothing found there means that model."""
        return status == 404 and _error(body).get("status") == "NOT_FOUND"

    def used_up(self, status: int, body: bytes, now: float) -> tuple[float, str] | None:
        """When to ask again and why not before, for an answer that needs no repeat to be believed: the quota of the day, or the
        credit that was paid in before. None for every other one. Of the day's quota the answer gives the name, but the wait
        beside it is one for a minute's quota. In its first hour the day may not have begun for Google, so the wait is short."""
        if status == 402:
            return now + SOON, "no credit is left for this key, and somebody has to add some at Google"
        broken = [v for x in _details(body) for v in (x.get("violations") if isinstance(x.get("violations"), list) else [])]
        if status != 429 or not any(isinstance(v, dict) and "PerDay" in str(v.get("quotaId")) for v in broken):
            return None
        old = (now - NEW_DAY) % 86400  # seconds since the day began
        return now + SOON + (0 if old < 3600 else 86400 - old), "its quota for the day is used up"

    def worth_reading(self, line: bytes) -> bool:
        return b'"usageMetadata"' in line or b'"candidates"' in line

    def usage(self, data) -> dict | None:
        """The tokens that an answer, or one item of a stream, says it took so far, in the Kernel's terms."""
        if not isinstance(data, dict):
            return None
        if "totalTokens" in data and "candidates" not in data:  # only a count was asked for, and it is free
            return dict.fromkeys(("input", "cache_read", "cache_write", "output", "reasoning"), 0)
        u = data.get("usageMetadata")
        if not isinstance(u, dict):
            return None

        def num(name: str) -> int:
            n = u.get(name)
            return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0
        asked, thought = num("promptTokenCount") + num("toolUsePromptTokenCount"), num("thoughtsTokenCount")
        out = max(num("candidatesTokenCount") + thought, num("totalTokenCount") - asked)
        if not asked and not out:
            return None
        cached = min(asked, num("cachedContentTokenCount"))
        return {"input": asked - cached, "cache_read": cached, "cache_write": 0, "output": out, "reasoning": min(thought, out)}

    def written(self, data) -> int:
        """How many characters of the model's own one item of a stream brings: what it thinks, says and gives to a tool."""
        return sum(len(str(part.get("text") or "")) + _size((part.get("functionCall") or {}).get("args"))
                   for part in _parts(data) if isinstance(part.get("functionCall") or {}, dict))

    def question(self, model: str, messages: list[dict]) -> tuple[str, dict]:
        """Where and how to put plain messages to the model, with no tools: the address and the request."""
        said = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages if m["role"] != "system"]
        rules = [{"text": m["content"]} for m in messages if m["role"] == "system"]
        return f"/v1beta/models/{_served(model)}:generateContent", {
            "contents": said, **({"systemInstruction": {"parts": rules}} if rules else {})}

    def listed(self, data: dict) -> list[str]:
        """The names, as Antigravity takes them, of the models in Google's list that answer such a question."""
        its = {google: name for name, google in _OTHERWISE.items()}
        names = [str(m.get("name")).removeprefix("models/") for m in _list(data.get("models"))
                 if isinstance(m, dict) and "generateContent" in _list(m.get("supportedGenerationMethods"))]
        return [its.get(name, name) for name in names]

    def answer(self, status: int, body: bytes) -> tuple[str | None, str, str]:
        """What came back to such a question: the model's text when it finished one by itself, else None, what was wrong in
        the Kernel's words, and the service's own words for it."""
        try:
            data = json.loads(body, object_pairs_hook=once)
        except (ValueError, RecursionError):
            data = None
        data = data if isinstance(data, dict) else {}
        error, blocked = _error(body), data.get("promptFeedback")
        found = data.get("candidates") if isinstance(data.get("candidates"), list) else []
        end = found[0].get("finishReason") if len(found) == 1 and isinstance(found[0], dict) else None
        parts = [x for x in _parts(data) if x.get("thought") is not True]
        text = "".join(x["text"] for x in parts if isinstance(x.get("text"), str))
        if status != 200 or error:
            return None, f"HTTP {status}" + (" and an error" if status == 200 else ""), str(error.get("message") or "")
        if isinstance(blocked, dict) and blocked.get("blockReason"):
            return None, "the model refused to answer", f"blockReason {blocked['blockReason']}"
        if end is None:
            return None, "HTTP 200 and a reply that is not one whole answer", ""
        if any("functionCall" in x for x in parts):
            return None, "the model asked for a tool, and it was offered none", ""
        if end != "STOP":
            return None, "the model's answer was cut off", f"finishReason {end}"
        return (text, "", "") if text.strip() else (None, "the model's answer is empty", "")

    def replied(self, body: bytes) -> bool:
        """Whether the model said something in it, or was kept from it, and not the service in its place."""
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            return False
        return isinstance(data, dict) and bool(data.get("candidates") or data.get("promptFeedback")) and not _error(body)


def _error(body: bytes) -> dict:
    """The error in an answer. A stream that was asked for in one piece brings a list."""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return {}
    data = data[0] if isinstance(data, list) and data else data
    error = data.get("error") if isinstance(data, dict) else None
    return error if isinstance(error, dict) else {}


def _details(body: bytes) -> list[dict]:
    return [x for x in _list(_error(body).get("details")) if isinstance(x, dict)]


def _list(x) -> list:
    return x if isinstance(x, list) else []


def _parts(data) -> list[dict]:
    found = data.get("candidates") if isinstance(data, dict) else None
    contents = [x.get("content") for x in found if isinstance(x, dict)] if isinstance(found, list) else []
    return [part for x in contents if isinstance(x, dict) and isinstance(x.get("parts"), list)
            for part in x["parts"] if isinstance(part, dict)]


def _size(x) -> int:
    if isinstance(x, dict):
        return sum(map(_size, x.values()))
    return sum(map(_size, x)) if isinstance(x, list) else len(x) if isinstance(x, str) else 0
