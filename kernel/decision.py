"""The channel to the decision maker (protected Kernel; spec #1: "the Kernel includes ... the channel to the decision
maker").

Through here the Kernel passes an instance's questions to the decision maker, asks the decision maker to approve specs
and locked Orders, and reports to the decision maker. The decision maker's input enters only through places SIA cannot
write (Kernel storage or the Kernel config).

Two kinds, chosen in the Kernel config:
- {"kind": "cli"}: a real decision maker, on the command line. To ask or to get an approval, the Kernel writes the
  matter in plain words as an inbox item (kernel/channel/inbox.json) and raises Waiting. The supervisor holds the Run at
  "waiting for the decision maker" and exits: no time and no money spent. The decision maker reads the inbox with
  `sia inbox`, answers each item with `sia answer`, `sia accept` or `sia reject`, then lets the Run go on with
  `sia resume`: the Kernel asks again at the same place, gets the answer this time, and hands it back to the same session.
- {"kind": "fake", ...}: a fake decision maker. It answers and approves at once from a script in the Kernel config,
  with no person; for tests and drills.
    "decision_maker": {"kind": "fake",
                       "answers": ["answer to question 1", ...],   # then default_answer
                       "default_answer": "...",
                       "approvals": [true, false, {"approve": false, "note": "..."}, ...]}  # then approve all

Every question and approval carries a key (given by the caller per Run and step, the same on resume); one key makes one
inbox item. Every exchange goes into kernel/channel/decision-log.jsonl (Kernel storage); reports go into
kernel/channel/reports.md.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from kernel import filelock

from kernel.limits import ConfigError
from kernel.records import brief, now

DEFAULT_ANSWER = "Use your judgement: take the simplest option, the easiest to undo."  # handed to the agent as the answer
# What an inbox item asks to approve when a yes locks whole Orders. The item holds their text ("shows_orders"); one
# recorded before it did says that it does not.
ORDERS, LABEL_APPROVAL = "Orders", "label the Order ready-for-agent"
TEXT_NOT_SHOWN = ("(The text of the Orders is not shown here: this was asked before the inbox held it. Read each Order where it "
                  "is kept before you approve: a yes locks it with the text it has then.)")
REPLY_KINDS = {"answer": "question", "accept": "approval", "reject": "approval"}


class Waiting(Exception):
    """Waiting for the decision maker's answer; str() is the plain-words note for people."""


class _Channel:
    def __init__(self, kernel_dir: Path) -> None:
        self.channel = kernel_dir / "channel"

    def _log(self, **entry) -> None:
        self.channel.mkdir(parents=True, exist_ok=True)
        with open(self.channel / "decision-log.jsonl", "a") as f:
            f.write(json.dumps({"time": now(), **entry}, ensure_ascii=False) + "\n")

    def report(self, text: str) -> None:
        self.channel.mkdir(parents=True, exist_ok=True)
        with open(self.channel / "reports.md", "a") as f:
            f.write(f"\n## {now()}\n\n{text}\n")
        self._log(kind="report", text=text)


class FakeDecisionMaker(_Channel):
    def __init__(self, spec: dict, kernel_dir: Path) -> None:
        super().__init__(kernel_dir)
        self.spec = spec
        self.state = kernel_dir / "state" / "fake-decision.json"

    def _next(self, key: str):
        used = json.loads(self.state.read_text()) if self.state.exists() else {}
        i = used.get(key, 0)
        script = self.spec.get(key) or []
        used[key] = i + 1
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps(used))
        return script[i] if i < len(script) else None

    def ask(self, question: str, context: str, key: str, **_) -> str:
        answer = self._next("answers")
        if answer is None:
            answer = self.spec.get("default_answer", DEFAULT_ANSWER)
        self._log(kind="question", context=context, question=question, answer=answer)
        return str(answer)

    def approve(self, what: str, content: str, key: str, **_) -> tuple[bool, str]:
        verdict = self._next("approvals")
        if isinstance(verdict, dict):
            ok, note = bool(verdict.get("approve")), str(verdict.get("note", ""))
        else:
            ok, note = (True if verdict is None else bool(verdict)), ""
        self._log(kind="approval", what=what, content=content, approved=ok, note=note)
        return ok, note

    def decided_by(self, key: str) -> str | None:
        return None  # the fake decision maker answers from its script and leaves no trace

    def open_items(self, attempt: str | None = None) -> list[dict]:
        return []

    def withdraw(self, attempt: str, number: int | None = None) -> None:
        pass  # the fake decision maker answers on the spot: no inbox item to withdraw

    def inbox_text(self) -> str:
        return "The fake decision maker is in use (Kernel config \"decision_maker\": {\"kind\": \"fake\"}). It answers on the spot: there are no inbox items."

    def inbox_records(self, order_of) -> dict:
        return {"items": [], "decided": []}

    def item(self, key: str) -> dict | None:
        return None  # it has no inbox

    def reply(self, number: int, kind: str, text: str, labels: list[str] | None = None) -> str:
        raise ConfigError("The fake decision maker is in use. It answers on the spot: there is no inbox item to answer.")


class CommandLineDecisionMaker(_Channel):
    """The real decision maker: inbox items live in kernel/channel/inbox.json (only the Kernel writes it); the decision maker answers with `sia` commands."""

    def __init__(self, kernel_dir: Path) -> None:
        super().__init__(kernel_dir)
        self.file = self.channel / "inbox.json"
        self.lock_file = self.channel / "inbox.lock"

    def _load(self) -> dict:
        return json.loads(self.file.read_text()) if self.file.exists() else {"next": 1, "items": []}

    def _write(self, data: dict) -> None:
        self.channel.mkdir(parents=True, exist_ok=True)
        filelock.replace_text(self.file, json.dumps(data, ensure_ascii=False, indent=1))

    def _settled(self, key: str, kind: str, fields: dict) -> dict | None:
        """The inbox item for key, if it is answered. If not: record one (not again if it exists), then raise Waiting."""
        with filelock.hold(self.lock_file):  # several Runs ask at once while the decision maker answers
            return self._settled_locked(key, kind, fields)

    def _settled_locked(self, key: str, kind: str, fields: dict) -> dict | None:
        data = self._load()
        item = next((i for i in data["items"] if i["key"] == key), None)
        if item and item["status"] == "answered":
            return item
        if item is None:
            item = {"number": data["next"], "key": key, "kind": kind, "status": "open", "asked_at": now(),
                    **fields}
            data["next"] += 1
            data["items"].append(item)
            self._write(data)
            self._log(kind=f"{kind}_waiting", number=item["number"], **fields)
        verb = "an answer" if kind == "question" else "an approval"
        raise Waiting(f"SIA is waiting for {verb} from the decision maker on item {item['number']}: {brief(_headline(item), 120)}")

    def ask(self, question: str, context: str, key: str, **_) -> str:
        item = self._settled(key, "question", {"question": question, "context": context,
                                                "attempt": key.split(":")[0]})
        return item["answer"]

    def approve(self, what: str, content: str, key: str, issue: int | None = None, ref: str = "",
                shows_orders: bool = False, **_) -> tuple[bool, str]:
        """shows_orders: the content holds the title and text of every Order a yes locks."""
        item = self._settled(key, "approval", {"what": what, "content": content, "attempt": key.split(":")[0],
                                               "issue": issue, **({"ref": ref} if ref else {}),
                                               **({"shows_orders": True} if shows_orders else {})})
        return bool(item["approved"]), item.get("note", "")

    def decided_by(self, key: str) -> str | None:
        """This matter was answered by the decision maker in the inbox: "human"; not answered yet: None."""
        item = self.item(key)
        return "human" if item and item["status"] == "answered" else None

    def item(self, key: str) -> dict | None:
        """The inbox item with this id; None when there is none."""
        return next((i for i in self._load()["items"] if i["key"] == key), None)

    def open_items(self, attempt: str | None = None) -> list[dict]:
        return [i for i in self._load()["items"]
                if i["status"] == "open" and (attempt is None or i.get("attempt") == attempt)]

    def copies(self, item: dict) -> list[dict]:
        """The open items that ask the decision maker the same as this one, itself included."""
        return _copies(self._load(), item)

    def withdraw(self, attempt: str, number: int | None = None) -> None:
        """Nothing reads the answers any more: this Run's unanswered inbox items (or only this one) are withdrawn. They
        are no longer shown and can no longer be answered."""
        with filelock.hold(self.lock_file):
            self._withdraw(attempt, number)

    def _withdraw(self, attempt: str, number: int | None) -> None:
        data = self._load()
        gone = [i for i in data["items"] if i["status"] == "open" and i.get("attempt") == attempt
                and number in (None, i["number"])]
        if not gone:
            return
        for i in gone:
            i.update(status="withdrawn", withdrawn_at=now())
        self._write(data)
        self._log(kind="withdrawn", attempt=attempt, numbers=[i["number"] for i in gone])

    def inbox_text(self) -> str:
        items = self.open_items()
        if not items:
            return "Nothing is waiting for your answer or approval."
        lines = [f"{len(items)} items wait for you:", ""]
        for i in items:
            if i["kind"] == "question":
                lines += [f"[Item {i['number']}] Question ({i.get('context', '')}; Run {i.get('attempt')})",
                          i["question"], f"Answer: sia answer {i['number']} \"your answer\"", ""]
            else:
                lines += [f"[Item {i['number']}] Please approve: {i['what']} (Run {i.get('attempt')})",
                          content_shown(i),
                          f"Approve: sia accept {i['number']} [\"note\"]; reject: sia reject {i['number']} \"reason\"", ""]
        return "\n".join(lines).rstrip()

    def inbox_records(self, order_of) -> dict:
        """What inbox_text prints, for a program: each part of an item on its own, so that nothing an agent wrote in one
        can pass for another item. order_of(item) names the Order it is about, or None."""
        return {"items": [{"number": i["number"], "kind": i["kind"], "run": i.get("attempt"), "order": order_of(i),
                           "about": i.get("what") or i.get("context", ""), "text": i.get("question") or content_shown(i),
                           "triage": i.get("triage_note", "")} for i in self.open_items()],
                "decided": []}

    def reply(self, number: int, kind: str, text: str, labels: list[str] | None = None) -> str:
        """The decision maker's reply. kind: answer (answer a question), accept / reject (approve / do not approve).
        labels: those on the Order asked about at the time of the answer, when that was looked up."""
        if kind not in REPLY_KINDS:
            raise ConfigError(f"Unknown reply: {kind!r}")
        text = (text or "").strip()
        if kind in ("answer", "reject") and not text:
            raise ConfigError("Not recorded: an answer and a rejection both need text (for a rejection, the reason; SIA follows it).")
        with filelock.hold(self.lock_file):
            return self._reply(number, kind, text, labels)

    def _reply(self, number: int, kind: str, text: str, labels: list[str] | None) -> str:
        data = self._load()
        item = next((i for i in data["items"] if i["number"] == number), None)
        if item is None or item["status"] != "open":
            raise ConfigError(f"Not recorded: no item {number} waits for you (see the inbox with `sia inbox`).")
        if item["kind"] != REPLY_KINDS[kind]:
            right = "sia answer" if item["kind"] == "question" else "sia accept or sia reject"
            raise ConfigError(f"Not recorded: item {number} is {'a question' if item['kind'] == 'question' else 'an approval request'}. "
                              f"Use {right}.")
        # The Kernel reads one copy of a request asked twice, and a person cannot tell which: all of them get the answer.
        same = _copies(data, item)
        for i in same:
            i.update(status="answered", answered_at=now(),
                     **({"answer": text} if kind == "answer" else {"approved": kind == "accept", "note": text}),
                     **({} if labels is None else {"labels": labels}))
        self._write(data)
        others = [i["number"] for i in same if i is not item]
        self._log(kind=f"{item['kind']}_answered", number=number, reply=kind, text=text,
                  **({"copies": others} if others else {}))
        said = {"answer": "answered", "accept": "approved", "reject": "not approved"}[kind]
        return f"Item {number} {said}." + "".join(f" Item {n} asked the same, so it gets the same answer." for n in others)


def _copies(data: dict, item: dict) -> list[dict]:
    """The open items with the same words from the same Run, `item` included. An item answered earlier is not one: a
    Run may ask the same again after a no, and that is a new request."""
    same = ("attempt", "kind", "what", "content", "question")
    return [i for i in data["items"] if i["status"] == "open" and all(i.get(f) == item.get(f) for f in same)]


def content_shown(item: dict) -> str:
    """What an approval's item shows."""
    old = item.get("what") in (ORDERS, LABEL_APPROVAL) and not item.get("shows_orders")
    return item.get("content", "") + (f"\n\n{TEXT_NOT_SHOWN}" if old else "")


def _headline(item: dict) -> str:
    return item.get("question") or f"{item.get('what')}: {item.get('content', '')}"


DecisionMaker = FakeDecisionMaker | CommandLineDecisionMaker


def from_config(raw: dict, kernel_dir: Path) -> DecisionMaker:
    spec = raw.get("decision_maker") if isinstance(raw, dict) else None
    kind = spec.get("kind") if isinstance(spec, dict) else None
    if kind == "cli":
        from kernel import triage
        if any(m not in triage.MODES for m in triage.modes(spec).values()):
            raise ConfigError(f"The Kernel config's decision_maker.triage is {spec.get('triage')!r}. "
                              "Write one tier for each of two kinds: {\"labels\": tier, \"questions\": tier} "
                              "(labels: approve follow-up Orders or not; questions: questions in the middle of a Run; "
                              "follow-up Orders of outside projects get their own \"projects\": tier, off when not written). "
                              "A tier is \"off\" (no triage agent), \"shadow\" (it only advises; you decide) or "
                              "\"on\" (its decision takes effect, except escalations).")
        return CommandLineDecisionMaker(kernel_dir)
    if kind == "fake":
        return FakeDecisionMaker(spec, kernel_dir)
    raise ConfigError("The Kernel config has no usable channel to the decision maker. Write \"decision_maker\": {\"kind\": \"cli\"}"
                      " (a real decision maker, who answers with `sia inbox` and other commands); in tests use {\"kind\": \"fake\", ...}.")
