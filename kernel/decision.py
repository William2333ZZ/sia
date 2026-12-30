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
SPEC, CHANGE = "spec", "change to a locked Order"  # the other two approvals a Run may ask for (kernel/order_ops.py)
TEXT_NOT_SHOWN = ("(The text of the Orders is not shown here: this was asked before the inbox held it. Read each Order where it "
                  "is kept before you approve: a yes locks it with the text it has then.)")
NO_OPINION = "SIA has no usable opinion"  # how an item's "triage_note" starts when the triage agent gave no decision that can be used
REPAIR = "docs/operator-guide.md, Repair a damaged record,"
REPLY_KINDS = {"answer": "question", "accept": "approval", "reject": "approval"}


class Waiting(Exception):
    """Waiting for the decision maker's answer; str() is the plain-words note for people."""


class Damaged(Exception):
    """A record of the inbox is damaged; str() says which one, for a person. Not a ConfigError: some callers go on after
    one of those as if there were no inbox, and this record may hold a person's no."""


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

    no_inbox = ""  # why there is no inbox to show (kernel/inbox.py); "" when there is one

    def waiting(self) -> list:
        """What the inbox shows; nothing without one."""
        return []

    def decided(self) -> list[dict]:
        """What an agent decided in the decision maker's place; nothing without a triage agent."""
        return []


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

    no_inbox = ("The fake decision maker is in use (Kernel config \"decision_maker\": {\"kind\": \"fake\"}). "
                "It answers on the spot: there are no inbox items.")

    def item(self, key: str) -> dict | None:
        return None  # it has no inbox

    def reply(self, number: int, kind: str, text: str, labels: list[str] | None = None) -> str:
        raise ConfigError("The fake decision maker is in use. It answers on the spot: there is no inbox item to answer.")


# {an inbox file: (which writing of it, its open items as JSON)}. An inbox keeps every item it ever had, and the
# dispatcher asks for the open ones several times a second.
_open: dict[Path, tuple] = {}


class CommandLineDecisionMaker(_Channel):
    """The real decision maker: inbox items live in kernel/channel/inbox.json (only the Kernel writes it); the decision maker answers with `sia` commands."""

    def __init__(self, kernel_dir: Path) -> None:
        super().__init__(kernel_dir)
        self.file = self.channel / "inbox.json"
        self.lock_file = self.channel / "inbox.lock"

    def _read(self) -> dict:
        return json.loads(self.file.read_text()) if self.file.exists() else {"next": 1, "items": []}

    def _load(self) -> dict:
        """The records, for all that finds, answers, withdraws or obeys an item. A damaged one stops that (Damaged)."""
        data = self._read()
        for i in data["items"]:
            if why := self.damage(i):
                raise Damaged(why)
        return data

    def _write(self, data: dict) -> None:
        self.channel.mkdir(parents=True, exist_ok=True)
        filelock.replace_text(self.file, json.dumps(data, ensure_ascii=False, indent=1))

    def damage(self, record) -> str:
        """What a damaged record holds up and what to do, in plain words; "" when it is whole."""
        if readable(record):
            return ""
        n = record.get("number") if isinstance(record, dict) else None
        what = f"missing or wrong: {', '.join(wrong_fields(record))}" if isinstance(record, dict) else "it is no record"
        return (f"{f'Item {n}' if type(n) is int else 'An item without a number'} in {self.file} is damaged ({what}): no answer is taken or "
                f"used until that record is repaired. Do not take it out of the file; {REPAIR} says how to repair it.")

    def waiting(self) -> list:
        """What the inbox shows, and nothing else goes by: the open items, and every damaged record as it is."""
        return [i for i in self._read()["items"] if self.damage(i) or i["status"] == "open"]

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
        headline = item.get("question") or f"{item.get('what')}: {item.get('content', '')}"
        raise Waiting(f"SIA is waiting for {verb} from the decision maker on item {item['number']}: {brief(headline, 120)}")

    def ask(self, question: str, context: str, key: str, **_) -> str:
        item = self._settled(key, "question", {"question": question, "context": context,
                                                "attempt": key.split(":")[0]})
        return item["answer"]

    def approve(self, what: str, content: str, key: str, attempt: dict | None = None, escalate: str = "", screen: str = "",
                matter: str = "", open_items: dict | None = None, decided=None, **fields) -> tuple[bool, str]:
        """decided: says what was decided on the Order itself by now (order_ops._decided). Then nobody is asked.
        fields: more for the record (request). The rest is for the triage agent alone (triage.TriageDecisionMaker)."""
        if decided and (word := decided()):
            return word == "approve", ""
        item = self._settled(key, "approval", request(what, content, key, **fields))
        return bool(item["approved"]), item.get("note", "")

    def decided_by(self, key: str) -> str | None:
        """This matter was answered by the decision maker in the inbox: "human"; not answered yet: None."""
        item = self.item(key)
        return "human" if item and item["status"] == "answered" else None

    def item(self, key: str) -> dict | None:
        """The inbox item with this id; None when there is none."""
        return next((i for i in self._load()["items"] if i["key"] == key), None)

    def open_items(self, attempt: str | None = None) -> list[dict]:
        at = filelock.stamp(self.file)
        if at is None or _open.get(self.file, (None,))[0] != at:
            _open[self.file] = at, json.dumps([i for i in self._load()["items"] if i["status"] == "open"])
        return [i for i in json.loads(_open[self.file][1]) if attempt is None or i.get("attempt") == attempt]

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


def request(what: str, content: str, key: str, issue: int | None = None, ref: str = "", shows_orders: bool = False,
            title: str = "", change: dict | None = None) -> dict:
    """What the inbox records of a request for a yes or a no. shows_orders: the content holds the title and text of every
    Order a yes locks. title: the Order's, when the content does not say it. change: the parts of a request to change an
    Order, each on its own (order_ops.op_amend)."""
    return {"what": what, "content": content, "attempt": key.split(":")[0], "issue": issue, **({"ref": ref} if ref else {}),
            **({"shows_orders": True} if shows_orders else {}), **({"title": title} if title else {}), **({"change": change} if change else {})}


def is_number(n) -> bool:
    """What an item can be called by. A program such as the console reads no larger whole number."""
    return type(n) is int and 0 <= n < 2 ** 53


# The fields that finding, answering and obeying an item go by, and when each one is whole.
_FIELDS = {
    "number": lambda i: is_number(i.get("number")),
    "key": lambda i: isinstance(i.get("key"), str),
    "kind": lambda i: i.get("kind") in ("question", "approval"),
    "status": lambda i: i.get("status") in ("open", "answered", "withdrawn"),
    "answer": lambda i: (i.get("kind"), i.get("status")) != ("question", "answered") or isinstance(i.get("answer"), str),
    "approved": lambda i: (i.get("kind"), i.get("status")) != ("approval", "answered") or isinstance(i.get("approved"), bool),
}


def wrong_fields(record: dict) -> list[str]:
    return [name for name, whole in _FIELDS.items() if not whole(record)]


def readable(record) -> bool:
    """A whole record: nothing in it is damaged."""
    return isinstance(record, dict) and not wrong_fields(record)


def _copies(data: dict, item: dict) -> list[dict]:
    """The open items that ask the same from the same Run, `item` included. An item answered earlier is not one: a
    Run may ask the same again after a no, and that is a new request."""
    same = ("attempt", "kind", "what", "content", "question", "change")
    return [i for i in data["items"] if i["status"] == "open" and all(i.get(f) == item.get(f) for f in same)]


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
                              "A tier is \"off\" (SIA gives no first opinion), \"shadow\" (it says what it would "
                              "decide; you decide) or \"on\" (it decides by itself, except what always goes to you).")
        return CommandLineDecisionMaker(kernel_dir)
    if kind == "fake":
        return FakeDecisionMaker(spec, kernel_dir)
    raise ConfigError("The Kernel config has no usable channel to the decision maker. Write \"decision_maker\": {\"kind\": \"cli\"}"
                      " (a real decision maker, who answers with `sia inbox` and other commands); in tests use {\"kind\": \"fake\", ...}.")
