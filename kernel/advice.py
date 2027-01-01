"""What SIA would answer to each thing that waits for the person's yes or no, and why (protected Kernel, ADR-0046).

The person decides. An advice only stands beside the thing: nothing here answers an item or approves an Order, and no
setting makes it do so. The keeper gives it in its round (kernel/keeper.py), once for each text of a thing, and again when it is
old. It is a request of its own, after the one about chores and Orders, so that what goes wrong with one of the two does not
touch the other.

- `waiting` finds the things: the requests in the inbox, and the Orders beside it that failed or that nobody approved.
- `give` picks those that go into one request (`to_ask`, `together`), has them written out (`handed`, `write`), asks, and
  keeps what came back: an advice, with a digest of the text that it is about, or one more try when the answer does not serve.
- `shown` gives the inbox the advices that are still about the text as it is.
- `outdated` stops a yes to an Order that has another text by now than the one that its advice is about.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from kernel import (agents, calls, desks, gates, inbox, keeper, launcher, order_drafts, order_ops, picking, runs,
                    step, supply, workflow_host)
from kernel.decision import NO_OPINION
from kernel.limits import ConfigError
from kernel.records import STATUS_PLAIN, brief, follow, now, wiped

POLICY_FILE = Path(__file__).with_name("advice_policy.md")
KIND = "advice"
ANSWERS = ("yes", "no")
MATERIAL, LIST = "waiting.md", "orders.md"
REQUEST_CHARS = 120_000  # of the things in one request
WHY_CHARS = 300          # of the reason that a person sees
# How many go together into a request, by how often they were asked about in vain (_in_vain): so one that no model can handle
# holds up no other one. After as many tries as there are numbers here a thing is left without an advice until its text changes.
TOGETHER = keeper.SHRINK
OLD = 6 * 3600           # seconds: how long an advice stands when SIA finishes an Order meanwhile (to_ask)
LONGEST_REST = 86_400    # seconds, for the things that were in a request without any answer (_no_answer)
# What of an item's record a person is asked to say yes to. Its number and the rest say only where it stands.
_ASKED = ("what", "title", "content", "change", "issue")
CUT = f"The rest is not here: this thing has more than the {keeper.ORDER_SHOWN} characters that you can see of one."
WITHHELD = "(The Kernel does not hand this text in: it holds a secret written out.)"
EDITED = "Its text on GitHub is another one by now."


@dataclass(frozen=True)
class Thing:
    """One thing that waits for the person's yes or no."""
    name: str        # "item 12", or "#7" for an Order beside the inbox
    digest: str      # of its text; "" for an Order on GitHub when nobody asked GitHub
    yes: int = 0     # which yes of the person the last Run on such an Order had: when that failed too, it is asked about again
    source: dict = field(default_factory=dict, repr=False, compare=False)   # the item, or the Order as it is in the queue
    # What the keeper is given about it (handed).
    asks: str = ""   # what a yes to an Order beside the inbox does, before its title
    title: str = ""  # as a person reads it: an agent's words in it are between “ and ”
    lines: tuple[str, ...] = ()  # none when its record cannot be read
    hits: tuple[keeper.Hit, ...] = ()
    alone: str = ""  # what the Kernel sees that needs a look of the person's own
    edited: bool = False  # and whether its text is another one than they can see (_edited)

    @property
    def item(self) -> int | None:
        return None if self.name.startswith("#") else int(self.name.removeprefix("item "))

    @property
    def number(self) -> int | None:
        return int(self.name[1:]) if self.name.startswith("#") else None


@dataclass(frozen=True)
class Advice:
    """What the keeper would answer in the person's place."""
    answer: str      # one of ANSWERS
    why: str         # in the keeper's words
    alone: str       # why the page must not take it together with others in one click, in the Kernel's words; "" when it may
    title: str       # what it is about: Thing.title as it was then


def read_back(rec, t: Thing) -> Advice | None:
    """The advice in this record of the state, when it is one and is about the thing as it is now."""
    if not _about(rec, t) or rec.get("answer") not in ANSWERS or not all(
            isinstance(rec.get(x), str) for x in ("why", "alone", "title", "at")):
        return None
    return Advice(rec["answer"], rec["why"], rec["alone"], rec["title"])


def _about(rec, t: Thing) -> bool:
    """Whether a record is about the thing as it is now. Where its text is not known, what is known counts."""
    return isinstance(rec, dict) and rec.get("yes") == t.yes and t.digest in ("", rec.get("digest"))


# ====================================================================== the things

def _on_github(k) -> bool:
    return (k.config.raw().get("github") or {}).get("kind") != "local"


def _beside(k, records: dict[int, dict], issues: list[dict] | None) -> list[int]:
    """The Orders in SIA's own queue that wait for a yes and that `sia inbox` shows: those without one (order_ops.without_yes)
    and those that the keeper handed up. An outside project's own queue is not the keeper's to look at (ADR-0027)."""
    waits = [n for n, *_ in order_ops.without_yes(desks.sia(k), records, None if _on_github(k) else issues)]
    handed_up = filter(None, map(keeper.order_of, keeper.open_escalations(k)))
    return [n for n in dict.fromkeys([*waits, *handed_up]) if not records.get(n, {}).get("held")]


def needs_queue(k, items: list[dict]) -> bool:
    """Whether anything may wait. While nothing does, GitHub is not asked."""
    return not _on_github(k) or bool(waiting(k, items, None))


def waiting(k, items: list[dict], issues: list[dict] | None) -> list[Thing]:
    """All that waits for the person's yes or no and has no opinion of the triage agent that it can use. items: whole records of
    the inbox. issues: SIA's queue; None when nobody read it."""
    out = [Thing(f"item {i['number']}", _digest([i.get(x) for x in _ASKED]), source=i) for i in items
           if i["kind"] == "approval" and (i.get("triage_note") or NO_OPINION).startswith(NO_OPINION) and not i.get("ref")]
    queue = None if issues is None else {i["number"]: i for i in issues if i["state"] == "open"}
    damaged: list[str] = []  # nobody can tell whether these wait
    records = {int(n): rec for n, rec in desks.sia(k).items.load(damaged).items()}
    beside = [n for n in _beside(k, records, issues) if str(n) not in damaged and (queue is None or n in queue)]
    # A Run needs a yes, and one that failed has ended. So only for the others with a yes are the Runs read.
    doubt = any(records.get(n, {}).get("lock") and not records[n].get("failed") for n in beside)
    taken = {picking.order_asked(i) for i in items} | {n for a in (k.runs.current() if doubt else ()) if runs.unfinished(a)
                                                       for desk, n in [desks.where(a) or (None, None)] if desk == desks.SIA}
    for n in beside:
        if n not in taken:
            order = (queue or {}).get(n)
            out.append(Thing(f"#{n}", keeper.item_digest(order) if order else "",
                             ((records.get(n) or {}).get("lock") or {}).get("version", 0), order or {}))
    return out


def _record(k, n: int) -> dict:
    """The record of an Order in SIA's own queue; that of another one may be damaged."""
    return desks.sia(k).items.load([]).get(str(n), {})


def _digest(parts: list) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _number(rec, what: str) -> int:
    return rec[what] if isinstance(rec, dict) and type(rec.get(what)) is int else 0


def _unanswered(kept: dict, things: list[Thing]) -> dict[str, dict]:
    """What is on record of each of these that was asked about in vain, as it is now; {} for one that was not. kept: that part
    of the state."""
    return {t.name: kept[t.name] if _about(kept.get(t.name), t) else {} for t in things}


def _in_vain(rec: dict) -> int:
    """How far such a thing goes behind the others, and into how small a request: by its tries, and by its last request without
    any answer (_no_answer)."""
    return _number(rec, "tries") + _number(rec, "silent")


def _rests(rec: dict) -> bool:
    until = rec.get("rests")
    return isinstance(until, float) and 0 < until - time.time() <= LONGEST_REST


def to_ask(k, things: list[Thing], judged: Iterable[keeper.Order], anew: bool = False) -> list[Thing]:
    """Those of what waits that have no advice as they are now, or an old one, and do not rest: the ones first that were asked
    about in vain the fewest times, and of these the ones without any. What SIA finished since can have done what an advice says is
    missing. So one is old when it is older than OLD and SIA finished an Order since. After them come all others from before that
    Order, to fill up the request: there those that contradict each other stand side by side.
    judged: the Orders that wait for the keeper's verdict. Of these, only the ones that it may not judge are the person's already.
    anew: another model is asked than the one those times are about."""
    first = {f"item {o.item}" if o.item is not None else f"#{o.number}" for o in judged if not o.person}
    kept, before = keeper.advices(k), _unanswered({} if anew else keeper.advices(k, "unanswered"), things)
    may = [t for t in things if t.name not in first and _number(before[t.name], "tries") < len(TOGETHER) and not _rests(before[t.name])]
    given = {t.name: keeper._moment(kept[t.name]["at"]) or 0.0 for t in may if read_back(kept.get(t.name), t)}
    aged = {name for name, at in given.items() if time.time() - at > OLD}
    finished = _last_finished(k, min(given.values())) if aged else 0.0
    out = [t for t in may if t.name not in given or given[t.name] < finished]
    return sorted(out, key=lambda t: (t.name in given and t.name not in aged, _in_vain(before[t.name]), t.name in given))


def together(k, things: list[Thing]) -> list[Thing]:
    """The first of these (to_ask) that go into one request: only such as were asked about in vain equally often."""
    times = [_in_vain(rec) for rec in _unanswered(keeper.advices(k, "unanswered"), things).values()]
    return [t for t, n in zip(things, times) if n == times[0]][:TOGETHER[min(times[0], len(TOGETHER) - 1)]] if things else []


def _last_finished(k, since: float) -> float:
    """When SIA last finished an Order of its own queue; 0.0 when it finished none after this moment. By the Kernel's own record,
    so that GitHub is not asked."""
    for e in reversed(follow(k, gates.Ended).ends):
        at = keeper._moment(e.get("time")) or 0.0
        if at <= since:
            break
        if e["event"] == "attempt_ended" and runs.is_succeeded(e):
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError):  # its record is gone or damaged
                if (desks.where(k.runs.get(e["attempt"])) or ("",))[0] == desks.SIA:
                    return at
    return 0.0


def look(k, items: list[dict], issues: list[dict], judged: list[keeper.Order], anew: bool) -> list[Thing]:
    """The dispatcher's look: those to ask about (to_ask). What is on record about another text, or waits no longer, goes."""
    things = waiting(k, items, issues)
    drop_old(k, things)
    return to_ask(k, things, judged, anew)


def drop_old(k, things: list[Thing]) -> None:
    """Take out each record about a thing that is not among these, which are all that wait, or about another text of it."""
    by_name = {t.name: t for t in things}
    for part in ("advice", "unanswered"):
        old = {name for name, rec in keeper.advices(k, part).items() if name not in by_name or not _about(rec, by_name[name])}
        if old:
            keeper.keep_advices(k, lambda kept: {name: rec for name, rec in kept.items() if name not in old}, part)


# ====================================================================== one request

def give(k, round_id: str, began: float, finished: Callable[[], list[dict] | None]) -> None:
    """The last part of a round: ask what the keeper would answer to what waits, and keep it. began: when the round did.
    finished: keeper.finished_lately, asked once in a round. Whatever goes wrong here is recorded and goes no further."""
    asked: list[Thing] = []
    extra: dict = {}
    try:
        outcome, why = _give(k, round_id, began, finished, asked, extra)
    except ConfigError as e:
        outcome, why = "paused", brief(str(e), 300)
        _count(k, asked, -1)  # no model was asked
    except Exception as e:
        outcome, why = "failed", f"The Kernel's side failed ({e.__class__.__name__}: {brief(str(e), 300)})"
    if outcome:
        k.record.event("advice_round", None, round=round_id, outcome=outcome, why=why, asked=[t.name for t in asked], **extra)


def _give(k, round_id: str, began: float, finished, asked: list[Thing], extra: dict) -> tuple[str, str]:
    """(the outcome, why), and "" for a round with nothing to ask. asked, extra: what it fills for the record."""
    s, problem = keeper.settings(k.config.raw())
    if problem or s.mode == "off" or gates.person_pause(k) or k.stop_requested():
        return "", ""
    cfg, _ = k.config.startable(k)
    program, model = keeper.judge(cfg)
    dm = workflow_host.decision_maker(k)
    items = dm.open_items()
    if program is None or not needs_queue(k, items):
        return "", ""
    issues = desks.sia(k).gh.list_issues()
    judged = keeper.waiting_orders(k, items, issues, s.screen, None) if s.order_tier != "off" else []
    things = handed(k, s, together(k, to_ask(k, waiting(k, items, issues), judged)), issues)
    if not things:
        return "", ""
    at, done = now(), finished()  # before the list: what SIA finishes from here on, no advice of this request knows
    known = keeper.known_orders(k, issues, k.runs.all(), done or [])
    asked += _that_fit(things)
    _count(k, asked, 1)  # before it is asked: one that brings this process down has had its try too
    ws = k.home / "work" / KIND / round_id
    keeper.prune(ws.parent)
    shutil.rmtree(ws, ignore_errors=True)
    (ws / "review").mkdir(parents=True)
    if not write(ws / "materials", asked, known, done is not None):
        return "failed", "The record of none of them can be read"
    a = {"id": round_id, "kind": keeper.KIND, "agent_pgid": None, "log_dir": str(k.runs_dir / keeper.KIND / round_id / KIND)}
    started, limit = time.monotonic(), float(cfg.limits.per_attempt_seconds)
    if model:
        ending, result = calls.ask(k, a, program, launcher.KEEPER, model, messages(s, ws / "materials"), min(limit, cfg.call_timeout_seconds))
        if result.ok:
            (ws / "review" / keeper.OUTPUT).write_text(result.output, encoding="utf-8", errors="replace")
    else:
        state = k.home / "run" / KIND / round_id / "001-keeper"
        keeper.prune(state.parent.parent)
        inst = launcher.Instance(launcher.KEEPER, Path(os.path.realpath(ws)), Path(os.path.realpath(state)),
                                 supply.program(program).family, None, k.keychain, k.sandbox_read)
        ending, result = calls.call(k, a, agents.from_config(cfg.agent).adapters[program], inst, prompt(s), cfg.limits.per_attempt_usd, cfg,
                                    lambda: limit - (time.monotonic() - started))
    extra.update(program=program, model=result.model or None, seconds=round(time.monotonic() - started, 2), tokens=result.tokens,
                 session=result.session_id)
    gates.call_ended(k, program, ending, result, time.monotonic() - started)
    if result.stop is not None:  # its plan, login or model service
        step.hold(k, a, program, result, launcher.KEEPER)
    if ending == "ok":
        _answers_again(k)
    elif ending in ("stopped", "quota", "login"):
        _count(k, asked, -1)  # it does not say that they are at fault
    else:
        _no_answer(k, asked, began, s.interval_minutes * 60)
    if ending == "stopped":
        return "stopped", "It was stopped"
    if ending != "ok":
        said = brief(f"{result.output}: {result.error}" if result.error else result.output, 200)
        return "failed" if result.stop is None else "paused", f"No answer came ({ending}; it said: {said})"
    entries, why = keeper.read_proposals(ws / "review")
    if entries is None:
        return "failed", why
    extra["given"], extra["missed"] = take(k, round_id, at, asked, entries)
    return "ok", ""


def _that_fit(things: list[Thing]) -> list[Thing]:
    """The first of these, up to REQUEST_CHARS. One alone is never longer (ORDER_SHOWN)."""
    out, left = [], REQUEST_CHARS
    for t in things:
        left -= sum(map(len, _section(t)))
        if left < 0 and out:
            break
        out.append(t)
    return out


def _count(k, things: list[Thing], more: int) -> None:
    """Their tries without an answer that can be read, this many more."""
    def counted(kept: dict) -> dict:
        before = _unanswered(kept, things)
        return {**kept, **{t.name: {**before[t.name], "digest": t.digest, "yes": t.yes, "tries": _number(before[t.name], "tries") + more,
                                    "at": now()} for t in things}}
    if things:
        keeper.keep_advices(k, counted, "unanswered")


def _no_answer(k, asked: list[Thing], began: float, interval: float) -> None:
    """The request about these got no answer at all: the service is away, or it cannot handle one of them. Nobody can tell which,
    so it is no try, and the one that was counted before it goes. Each of them gets the number that this request has in the row
    of those without any answer ("silent"), and whatever has one rests from then on: an interval after the first request in the
    row, then twice as long after each."""
    _count(k, asked, -1)
    names = {t.name for t in asked}

    def change(kept: dict) -> dict:
        row = 1 + max((_number(rec, "silent") for rec in kept.values()), default=0)
        until = began + min(interval * 2 ** min(row - 1, 20), LONGEST_REST)
        return {name: {**rec, "silent": row if name in names else rec["silent"], "rests": until} if name in names or _number(rec, "silent")
                else rec for name, rec in kept.items()}
    keeper.keep_advices(k, change, "unanswered")


def _answers_again(k) -> None:
    """An answer came, so the service works: the row of requests without any is over, and nothing rests."""
    _change_silent(k, silent=0, rests=0.0)


def rests_no_more(k) -> None:
    """The model answered the request about chores and Orders, so the service is back, and nothing rests. The row stays: one of
    the things in it may be what the model cannot handle, and it is to block no other again."""
    _change_silent(k, rests=0.0)


def _change_silent(k, **change) -> None:
    """Change this in each record of a thing that was in a request without any answer."""
    if any(_number(rec, "silent") for rec in keeper.advices(k, "unanswered").values()):
        keeper.keep_advices(k, lambda kept: {name: {**rec, **change} if _number(rec, "silent") else rec
                                             for name, rec in kept.items()}, "unanswered")


# ====================================================================== what the keeper is given

def handed(k, s: keeper.Settings, things: list[Thing], issues: list[dict]) -> list[Thing]:
    """The same things, each with what the keeper is given about it. One whose record cannot be read stays without."""
    if not things:
        return []
    dm = workflow_host.decision_maker(k)
    verdicts = keeper.order_verdicts(k)
    printed, left, taken, out = inbox.as_printed(k, dm), _left(verdicts), set(), []
    for t in things:
        try:
            told = _order(k, s, t, taken) if t.item is None else _item(k, s, t, *printed[t.item], issues, taken)
            out.append(replace(told, alone=told.alone or left.get((t.name, t.digest), "") or left.get((t.name, ""), ""),
                               edited=_edited(k, t, verdicts)))
        except Exception:
            out.append(t)
    return out


def _left(verdicts: list[dict]) -> dict[tuple[str, str], str]:
    """{(a thing, the digest of its text; "" when that cannot change): why the keeper's verdict or the Kernel left it to the
    person}."""
    items = {(f"item {n}", ""): said for n, said in keeper.left_to_a_person(verdicts).items()}
    beside = {(f"#{n}", digest): said for (n, digest), said in keeper.handed_up(verdicts).items()}
    return {at: _said_before(*said) for at, said in (items | beside).items()}


def _edited(k, t: Thing, verdicts: list[dict]) -> bool:
    """Whether an Order beside the inbox has another text on GitHub than the person can see of it in SIA: the one that its last
    Run had, or, when it never had a yes, the one that was handed up."""
    if t.item is not None or not _on_github(k):
        return False
    if lock := _record(k, t.number).get("lock"):
        return any(t.source[x] != lock[x] for x in ("title", "body"))
    then = {digest for n, digest in keeper.handed_up(verdicts) if n == t.number and digest}
    return bool(then) and not then & {t.digest, keeper.item_digest({**t.source, "labels": []})}  # a new label is no new text


def _project(k, item: dict) -> tuple[str, str] | None:
    """The outside project that the Run asking is one of, and its goal as the Run recorded it ("" when nobody wrote one
    down); None when the Run is SIA's own."""
    attempt = item.get("attempt")
    if not isinstance(attempt, str) or not re.fullmatch(r"a-[0-9]{1,9}", attempt):
        return None
    try:
        run = k.runs.get(attempt)
    except (OSError, ValueError):
        return None
    project = run.get("project") if isinstance(run, dict) else None
    if not isinstance(project, dict) or not isinstance(project.get("name"), str):
        return None
    name = wiped(keeper.clean(project["name"], 80)).strip()
    if not name:
        return None
    goal = project.get("goal")
    return name, goal if isinstance(goal, str) and goal.strip() else ""


def _item(k, s: keeper.Settings, t: Thing, title: str, below: str, issues: list[dict], taken: set[str]) -> Thing:
    """An item of the inbox, with its title and all that is printed below it."""
    item, n, words = t.source, picking.order_asked(t.source), s.screen == "words"
    lines, whole = _quoted([("What the person reads about it:", below)])
    if project := _project(k, item):
        # In a quote block of its own, so the goal never cuts into what the Order's own text is given.
        source = f"It comes from a Run of the outside project {project[0]}. "
        head = _quoted([(source + "What its owner wants from it:", project[1])])[0] if project[1] else (
            source + "Nobody wrote down what its owner wants from it.", "")
        lines = (*head, *lines)
    order = next((i for i in issues if i["number"] == (n or item.get("issue"))), {"number": n, "title": "", "body": "", "labels": []})
    by_kernel = item["what"] == picking.DONE_BY_WHAT  # what an agent wrote of it is the title alone (picking._done_ask)
    text = {"title": item.get("title") or "", "body": "" if by_kernel else item["content"]}
    if n is not None:  # an Order that picking proposed: the same rules as before a verdict
        why, text = keeper.person_only(order, item, None, words), order
    else:
        why = keeper.labels_problem(order["labels"]) or _kernel_change(k, item) or keeper.screened_out(text["title"], text["body"], words)
    return _with_hits(s, replace(t, title=title, lines=lines), why, whole, text, n is not None, taken)


def _kernel_change(k, item: dict) -> str:
    """Whether a yes to this request, which is no Order that picking proposed, lets the Kernel be changed: an Order in it has
    the tag, or a Run that changes the Kernel asks."""
    try:
        run = k.runs.get(item["attempt"])
    except (OSError, ValueError):
        return "It cannot be read which Run asks"
    titles = (re.sub(r"^#\d+ ", "", line) for line in item["content"].split("\n"))
    return "It is an Order that changes the Kernel" if keeper.on_kernel_line(run) or any(map(order_drafts.kernel_tag, titles)) else ""


def _order(k, s: keeper.Settings, t: Thing, taken: set[str]) -> Thing:
    """An Order beside the inbox, with how its last Run ended and what Review said of that."""
    order = {**t.source, "labels": [x for x in t.source["labels"] if x != order_ops.FAILED_LABEL]}  # to do it again is what is asked
    once = order_drafts.without_draft(order["body"], keeper.draft_in(order["body"]), order["title"])
    parts = [("Its text:", once or order["body"])]
    desk = desks.sia(k)
    if run := order_ops.last_run(desk, t.number):
        parts.append((f"How its last Run ended (Run {run['number']}, {STATUS_PLAIN[run['status']]}):", run.get("reason") or ""))
        review = next((h["result"] for h in reversed(run["history"]) if h.get("role") == "reviewer" and isinstance(h.get("result"), dict)), None)
        if review:
            parts.append((f"What Review said last ({'it passed' if review.get('verdict') == 'pass' else 'it did not pass'}):",
                          str(review.get("report") or "")))
    lines, whole = _quoted(parts)
    asks = f"{order_ops.asks_for_yes(order_ops.failed(_record(k, t.number), t.source))} "
    return _with_hits(s, replace(t, asks=asks, title=inbox.quoted(order["title"]), lines=lines), keeper.person_only(order, None, None, s.screen == "words"),
                      whole, order, once is not None, taken)


def _quoted(parts: list[tuple[str, str]]) -> tuple[tuple[str, ...], bool]:
    """What others wrote, each part a quote below the Kernel's words for it; whether all of it is there. Together the parts
    have the length that an Order may have. What looks like a key is taken out before anything is cut."""
    lines, left = [], keeper.ORDER_SHOWN
    for head, words in parts:
        words = wiped(keeper.clean(words, len(words), lines=True))
        words = WITHHELD if order_drafts.secret(words) else words
        if left > 0:
            lines += [head, "", *keeper.quoted(words, left), ""]
        left -= len(words)
    return (*lines, *([CUT, ""] if left < 0 else [])), left >= 0


def _with_hits(s: keeper.Settings, t: Thing, why: str, whole: bool, text: dict, picked: bool, taken: set[str]) -> Thing:
    """The thing with why it is one for a look of the person's own (why, or what is found here), else with what the keeper
    weighs for that: the Kernel's note, and the hits of the word screen that it answers (keeper.screen "agent"). text: a title
    and a body. picked: the body holds all of it as a draft."""
    why, hits = why or ("" if whole else keeper.TOO_LONG), ()
    if not why and s.screen == "agent":
        hits = keeper.screen_hits({x: wiped(text[x]) for x in ("title", "body")}, picked, taken)
        why = keeper.TOO_MANY_HITS if len(hits) > keeper.MAX_HITS else ""
    if why:
        return replace(t, alone=in_plain_words(why))
    draft = keeper.draft_in(text["body"]) if picked else None
    note = keeper.kernel_note(order_drafts.draft_text(draft) if draft else keeper.order_text(text["title"], text["body"]), POLICY_FILE.name)
    return replace(t, lines=(*t.lines, *([note, ""] if note else [])), hits=hits)


def _section(t: Thing) -> list[str]:
    return [f"## {t.name}", "", wiped(f"{t.asks}{t.title}"), "", *t.lines, *keeper.hit_lines(t.hits)] if t.lines else []


def write(materials: Path, things: list[Thing], known: dict[int, keeper.Known], whole: bool) -> bool:
    """What the keeper is given: its rules, the things, and the list of Orders (keeper.known_lines). Whether there is
    anything to advise on."""
    if not any(t.lines for t in things):
        return False
    materials.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(POLICY_FILE, materials / POLICY_FILE.name)
    lines = ["# What waits for the owner's yes or no", "", keeper.UNTRUSTED, "In a title, others wrote the words between “ and ”.", "",
             *(line for t in things for line in _section(t))]
    (materials / MATERIAL).write_text("\n".join(lines) + "\n")
    lines = [f"# The open Orders, and those finished in the last {keeper.RECENT_DAYS} days", "", *keeper.known_lines(known, whole)]
    (materials / LIST).write_text("\n".join(lines) + "\n")
    return True


def prompt(s: keeper.Settings, asked: bool = False) -> str:
    """The kickoff: where the rules are, and what the answer looks like. asked: as for keeper.prompt."""
    agent = s.screen == "agent"
    entry = ('exactly one entry for each thing in waiting.md: {"target": "<its name, as in the heading>", "answer": "yes" | "no", '
             f'"reason": "<one or two sentences, at most {WHY_CHARS} characters>", ' + ('"screen": [...], ' if agent else "")
             + '"owner_only": [...]}.' + (keeper.SCREEN_RULE if agent else ""))
    if asked:
        return (f"{keeper.MARK} Goal: say what you would answer to each thing that waits for the owner's yes or no.\n"
                f"{POLICY_FILE.name}, below, says how. The next message holds {MATERIAL} and {LIST}. {keeper.QUOTES}\n"
                f"Answer with only a JSON array, no code fence and no words around it, with {entry}")
    return (f"{keeper.MARK} {calls.WORKER}\nGoal: say what you would answer to each thing that waits for the owner's yes or no.\n"
            f"Read ../materials/{POLICY_FILE.name} first: it says how, and it wins over worker.md where they differ. "
            f"Then read {MATERIAL} and {LIST} there. {keeper.QUOTES}\n"
            f"Write ./{keeper.OUTPUT}: a JSON array with {entry}")


def messages(s: keeper.Settings, materials: Path) -> list[dict]:
    """The question for a model that the Kernel asks itself, as keeper.messages: the rules apart from what others wrote."""
    return [{"role": "system", "content": f"{prompt(s, asked=True)}\n\n===== {POLICY_FILE.name} =====\n\n{(materials / POLICY_FILE.name).read_text()}"},
            {"role": "user", "content": "\n".join(f"===== {name} =====\n\n{(materials / name).read_text()}" for name in (MATERIAL, LIST))}]


# ====================================================================== what it answers

_NAME = re.compile(r"(?:#+\s+)?\[?\s*(?:(item)\s+([0-9]{1,9})|(#[0-9]{1,9}))\s*\]?", re.I)


def _named(target) -> str:
    """The name of a thing in an entry. "## Item 4" and "[item 4]" say clearly which one is meant; a bare number does not."""
    m = _NAME.fullmatch(target.strip()) if isinstance(target, str) else None
    return "" if m is None else f"item {int(m[2])}" if m[1] else m[3]


def _read(x, t: Thing) -> tuple[Advice | None, str]:
    """The advice in an entry on this thing, or why it cannot be read."""
    answer, reason = x.get("answer"), x.get("reason")
    answer = answer.strip().lower() if isinstance(answer, str) else answer
    if answer not in ANSWERS:
        return None, f"the answer {brief(repr(answer), 40)} is neither yes nor no"
    reason = keeper.clean(reason, WHY_CHARS) if isinstance(reason, str) else ""
    if not reason:
        return None, "it gives no reason"
    alone = t.alone or _alone(t, keeper.screen_answers(x))
    return Advice(answer, reason, f"{EDITED} {alone}".strip() if t.edited else alone, t.title), ""


def _alone(t: Thing, p: dict) -> str:
    """The keeper's answers on the word hits count by the same rule as for a verdict (keeper.screen_problem)."""
    if p.get("owner_only"):
        p = {**p, "owner_only": [part for part in p["owner_only"] if part]}  # a blank one names nothing
    if not keeper.screen_problem(t, p):
        return ""
    if p.get("owner_only"):
        return _OWNER_ONLY.format(inbox.quoted(p["owner_only"][0]))
    if t.hits:
        return f"It has words about {_kinds(order_drafts.KIND_EN[h.category] for h in t.hits)}, and SIA did not show that it only mentions them."
    return "SIA did not say whether only you may decide on a part of it."


def take(k, round_id: str, asked_at: str, things: list[Thing], entries: list) -> tuple[int, dict[str, str]]:
    """Keep the advice on each thing that has one entry which can be read. Returns how many have, and why the others have
    not: for these the try stays counted."""
    given, missed = {}, {}
    for t in things:
        mine = [x for x in entries if isinstance(x, dict) and _named(x.get("target")) == t.name]
        if len(mine) != 1:
            missed[t.name] = f"{len(mine)} entries" if t.lines else "its record cannot be read"
            continue
        got, why = _read(mine[0], t)
        if got is None:
            missed[t.name] = why
        else:
            given[t.name] = {"digest": t.digest, "yes": t.yes, "round": round_id, "at": asked_at, **vars(got)}
            k.record.event("advice_given", None, round=round_id, **_at(t), **vars(got))
    keeper.keep_advices(k, lambda kept: {**kept, **given})
    keeper.keep_advices(k, lambda kept: {name: rec for name, rec in kept.items() if name not in given}, "unanswered")
    return len(given), missed


def _at(t: Thing) -> dict:
    return {"item": t.item, "order": t.name if t.item is None else None}


# ====================================================================== in words for somebody who writes no code

_KINDS = {"limits or permissions": "what SIA may do", "credentials": "passwords or keys", "publishing outside SIA": "publishing something",
          "deleting data": "deleting data", "money or accounts": "money or accounts", "repository visibility": "who can see the code"}
_OWNER_ONLY = "SIA says that only you may decide on a part of it: {0}."
_WHOLE_KINDS = {
    order_drafts.REASON_EN[order_drafts.KERNEL]: inbox.CHANGES_KERNEL_PLAIN,
    order_drafts.REASON_EN[order_drafts.DISGUISE]: "A part of its text looks as if it was disguised.",
    order_drafts.REASON_EN[order_drafts.INFERRED]: "It holds an answer that AI guessed and nobody confirmed.",
    order_drafts.SECRET: "It has a password or a key written out in it.",
}
# What the Kernel says when it leaves something to a person (keeper.person_only, keeper.final_verdict and those beside them),
# and the same for that person. A reason that is not here is one of SIA's own making, which they need not know (LEFT).
LEFT = "SIA leaves this one to you."
_PLAIN = tuple((re.compile(pattern), words) for pattern, words in (
    (r"label kernel-line|an Order that changes the Kernel", inbox.CHANGES_KERNEL_PLAIN),
    (r"an outside project's Order", "It belongs to another project, not to SIA."),
    (r"it takes the ['\"]?(.*?)['\"]? Line \(", "It is work for the {0} Line, not for the one that SIA works on by itself."),
    (r"Too long: over the ", "It is longer than what SIA can read at once."),
    (re.escape(keeper.TOO_MANY_HITS), "It speaks of things like deleting data, money or passwords in too many places for SIA to check each."),
    (r"contains invisible|has escapes nested|mixes ", _WHOLE_KINDS[order_drafts.REASON_EN[order_drafts.DISGUISE]]),
    (r"The title or body is empty", "It does not say what should be done."),
    (r"(?:judged a word screen hit a request|named something only a person may decide)[^\u300c]*\u300c(.*)\u300d$", _OWNER_ONLY),
    (r"cannot read this Order's draft|cannot be read which Run asks", "SIA cannot read all of what was recorded about it."),
    (r"no longer the copy the Kernel screened", EDITED),
    (r"It failed before", "SIA tried it before, and it failed."),
    (r"has the title of #(\d+), or delivers the same", "It looks like the same thing as #{0}."),
    (r"approved (?:today|this round) already", "SIA had said yes to as many Orders as it may."),
))


def _kinds(kinds: Iterable[str]) -> str:
    return ", ".join(dict.fromkeys(_KINDS.get(x, x) for x in kinds))


def in_plain_words(why: str) -> str:
    """Why the Kernel leaves a thing to the person."""
    if m := re.search(r"judged by content that it involves: (.*)$", why):
        kinds = order_drafts.named(m[1].split(", "))
        whole = next((_WHOLE_KINDS[x] for x in kinds if x in _WHOLE_KINDS), "")
        return whole or f"It has words about {_kinds(kinds)}, and that is yours to decide."
    found = next(((words, m) for pattern, words in _PLAIN if (m := pattern.search(why))), None)
    return found[0].format(*(x if x.isdigit() else inbox.quoted(x) for x in found[1].groups())) if found else LEFT


def _said_before(by_keeper: bool, why: str) -> str:
    return f"SIA looked at it before and left it to you: {inbox.quoted(why)}." if by_keeper else in_plain_words(why)


# ====================================================================== for the inbox, and for a yes

def shown(k, dm) -> list[dict]:
    """The advice on each thing that waits, for `sia inbox`. GitHub is not asked: what somebody changed there since is found by
    the next look of the keeper (drop_old), and by a yes (outdated). So its title can be a newer one than the inbox shows.
    Whatever is wrong with the records, the inbox goes on without."""
    try:
        kept = keeper.advices(k) if keeper.settings(k.config.raw())[0].mode != "off" else {}
        if not kept:
            return []
        items, issues = _undamaged(dm), None if _on_github(k) else desks.sia(k).gh.list_issues()
        found = [(t, x) for t in waiting(k, items, issues) if (x := read_back(kept.get(t.name), t))]
        return [{**_at(t), **vars(x), "at": kept[t.name]["at"]} for t, x in found]
    except Exception:
        return []


def _undamaged(dm) -> list[dict]:
    """The items of the inbox. A damaged one stops only an answer to an item (decision.Damaged), nothing here."""
    return [i for i in dm.waiting() if not dm.damage(i)]


def outdated(k, n: int, issue: dict) -> bool:
    """Whether the advice on Order n that the person can have read is about another text than this one, which their yes would
    lock. That advice goes with this answer, so that they are told once. An inbox that cannot be read stops no yes."""
    kept = keeper.advices(k) if keeper.settings(k.config.raw())[0].mode != "off" else {}
    if not kept:
        return False
    beside = kept.get(f"#{n}")
    old = {f"#{n}"} if isinstance(beside, dict) and beside.get("digest") != keeper.item_digest(issue) else set()
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, ConfigError):
        old |= {name for i in _undamaged(workflow_host.decision_maker(k))
                if (name := f"item {i['number']}") in kept and not _shows(k, i, n, issue)}
    if old:
        keeper.keep_advices(k, lambda kept: {name: rec for name, rec in kept.items() if name not in old})
    return bool(old)


def _shows(k, item: dict, n: int, issue: dict) -> bool:
    """Whether what this item says of Order n is its text as it is now; True when it does not show that Order."""
    content = item["content"]
    if picking.order_asked(item) == n:
        return keeper.screened_body(content, n, issue["title"]) == issue["body"]
    shown = item.get("shows_orders") and f"\n\n#{n} " in content
    return not shown or f"\n\n{order_ops.as_shown(desks.sia(k), n, issue)}\n\n" in content + "\n\n"
