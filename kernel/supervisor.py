"""The supervisor (protected Kernel): runs one Run to its end under the resource limits, the stop switch and the single-call timeout.

A Run's loop:
1. ask the Workflow (SIA's own part, run apart in the sandbox) "who does what next";
2. the Kernel works out the amount left = min(left in this Run, left in total) and gives it to the agent adapter as
   the single-call budget;
3. start the agent in the sandbox and watch while waiting: the stop switch, the time limit, the single-call timeout;
   when any one trips, end its whole process group;
4. read the cost, book it, write the delivery record; overspending, errors, timeouts and stops are all wrapped up here.

The boundary between the Kernel and SIA's own part is the process boundary of step 1: the Workflow can only send and
receive a piece of JSON on standard input/output; it gets no Kernel object and cannot write the Kernel store.
Protocol (extended by locked Order #14, see kernel/workflow_host.py):
  input   {"mode": "work", "request": the improvement asked for, "item": the Order, "history": [{"role", "ok", "output", ...}, ...]}
  output  {"next": {"role": "implementer"|"reviewer", "prompt": "...", "step": "..."}}
     or   {"kernel": {"op": ..., ...}} (a Kernel operation: review copy, ask for approval, GitHub channel)
     or   {"done": {"ok": true|false, "summary": "..."}}
The question channel is in kernel/workflow_host.py, the lock check in kernel/desks.py, the review copy in
kernel/review_copy.py, and serving (`sia serve`) in kernel/dispatch.py (one at a time) and kernel/parallel.py (several at once).

Home layout (<home>):
  kernel/config.json         the Kernel config the user fills in (with the three resource limits)
  kernel/records/            the delivery record (only the Kernel writes it)
  kernel/state/attempts/     each Run's state
  kernel/state/stop          the stop switch
  kernel/runs/<Run>/         process log: the full raw output of every run in this Run (agents and the Workflow),
                             numbered in order (stream-json with tool calls; Claude Code's thinking too when it prints it), kept for good
  kernel/channel/            exchanges with the decision maker (kernel/decision.py)
  work/<Run>/impl|review     workspace: this Run's work copy and review copy
  run/<Run>/<seq>-<role>     the instance state folder the Kernel makes at each start; when the Run ends it keeps the
                             agent's conversation and loses the rest (calls.clean_ended)
"""

from __future__ import annotations

import fcntl
import json
import os
import signal
import time
from pathlib import Path
from typing import Callable

from kernel import (agents, config, decision, dispatch, inbox, login_check, desks, gates, landing, launcher, limits,
                    publish, seats, supply, workflow_host, order_ops, order_queue, plan_usage)
from kernel import (calls, candidate_checks, keeper, kernel_gate, kernels, line_packages, onboard, order_moves, picking,
                    project_flow, projects,
                    resuming, runs, sandbox_run, survivors, triage)
from kernel import parallel as pool
from kernel.records import now as records_now
from kernel.records import Record, attempt_text, brief, exactly_now, summary_text

STOP_ACK_SECONDS = 8  # how long the stop command waits for the supervisor to confirm; with the grace to end processes, 10 seconds at most

# What the dispatcher writes into the stop switch on SIGTERM (other stops write Run ids or "all"): a Run stopped this
# way is recorded with stop_kind "service" (ADR-0033).
SERVICE_STOP = "SIGTERM"


class Kernel:
    def __init__(self, home: Path) -> None:
        self.home = Path(os.path.realpath(home))
        self.kernel_dir = self.home / "kernel"
        self.config = config.Config(self.kernel_dir)
        self.state_dir = runs.state_dir(self.kernel_dir)
        self.stop_switch = self.kernel_dir / "state" / "stop"
        self.runs_dir = self.kernel_dir / "runs"
        self.record = Record(self.kernel_dir)
        self.runs = runs.RunStore(self, landing.interrupted, calls.clean_ended, seats.perhaps_seated)
        self.signalled = False
        self.driving: tuple[desks.Desk, int] | None = None  # the Order of the Run this process drives
        # In parallel each Run is driven by its own supervisor process (kernel/parallel.py, ADR-0016). Such a process
        # does not clear the stop switch: one stop must stop everything, and the dispatcher clears the switch after every
        # Run has stopped.
        self.worker = False

    def clear_stop(self) -> None:
        if not self.worker:
            self.stop_switch.unlink(missing_ok=True)

    def kill_run(self, a: dict) -> None:
        sandbox_run.kill_group(a.get("agent_pgid"), signal.SIGKILL)
        if a.get("workspace"):
            self.clear(a, Path(a["workspace"]))

    def clear(self, a: dict, attempt_dir: Path) -> None:
        """End the processes this workspace's instance left (that started their own session, out of reach of the
        process group). If some cannot be ended, this Run cannot succeed: no one can say who still writes in the workspace."""
        killed, left = survivors.clear(attempt_dir)
        if killed:
            self.record.event("survivors_killed", a["id"], killed=killed, left=left)
        if left:
            a["survivors_left"] = f"{left} processes that a program left behind cannot be ended and may still change the work copy, so this Run ends as failed."

    @property
    def keychain(self) -> bool:
        """Whether instances read the keychain: not when the Kernel keeps Claude Code's own long-lived login (#22), and
        not in a home whose seats do not include Claude Code (config.reads_keychain). Linux has no keychain."""
        return config.reads_keychain(self.kernel_dir)

    @property
    def keychain_exposed(self) -> str:
        """Why no Run may start: the keychain's GitHub login next to a public SIA repo (desks.keychain_exposed)."""
        return desks.keychain_exposed(self)

    @property
    def sandbox_read(self) -> tuple[Path, ...]:
        """Kernel config sandbox_read: folders instances on Linux can also read (launcher.checked_read). Not used on macOS."""
        if launcher.SYSTEM != "linux":
            return ()
        return launcher.checked_read(self.config.raw().get("sandbox_read"), self.home)

    def login_dir(self, program: str) -> Path:
        """A program's own login in the SIA home, outside the Kernel store: when its launch links login files
        (launcher.SECRETS), they come from here and only they are readable and writable (ADR-0017). A program whose
        Kernel config section names its own directory (agents.login_dir) uses that one."""
        return agents.login_dir(self, program)

    # ---------------------------------------------------------------- two agent programs (#95)

    def programs(self, a: dict, team) -> None:
        """Before a new Run's first agent call, fix its slot and the program for each role."""
        if "programs" in a:
            return
        busy = {o["slot"] for o in self.runs.all() if o["id"] != a["id"] and runs.is_running(o)
                and "slot" in o}
        notes = team.assign(a, busy, gates.paused_programs(self))
        self.runs.save(a)
        self.record.event("programs_assigned", a["id"], slot=a["slot"], programs=a["programs"], notes=notes)

    # ------------------------------------------------------------ commands

    def lock(self, busy: str = "SIA did not start: a Run is already in progress.") -> None:
        """Only one command at a time may change SIA's state (run a Run, approve, answer); the lock is released when the process exits."""
        self.kernel_dir.mkdir(parents=True, exist_ok=True)
        self.lock_file = open(self.kernel_dir / "supervisor.lock", "w")
        try:
            fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise runs.Refused(busy) from None

    def run(self, request: str) -> tuple[int, str]:
        try:
            cfg, adapter = self.config.startable(self)
            self.lock()
            if paused := gates.pause_text(self):
                raise runs.Refused(f"SIA did not start a new Run. {paused}")
            self.preflight(cfg)
        except (limits.ConfigError, runs.Refused) as e:
            self.record.event("start_refused", None, request=request, reason=str(e))
            return runs.EXIT_REFUSED, str(e)
        return landing.drive(self, landing.start(self, request, cfg), cfg, adapter)

    def serve(self, until_idle: bool = False) -> tuple[int, str]:
        """Serve: do the work the decision maker approved, one Order after another by dependency; with nothing left
        to do, stop and report (locked Order #14)."""
        try:
            parallel = self.config.checked().parallel_attempts
        except limits.ConfigError:
            parallel = 1  # a config with problems goes the way below, which refuses it in plain words
        if parallel > 1:
            return pool.serve(self, until_idle)
        return dispatch.serve(self)

    def approve(self, numbers: list, note: str = "") -> tuple[int, str]:
        """The decision maker approves and locks Orders. This works while SIA runs too (locked Order #39): the lock
        records are read and rewritten under their own file lock, so they do not overwrite a running serve; serve gets
        them the next time it takes an Order, and a free slot takes it at once."""
        try:
            ok, text = order_ops.approve(self, numbers, note)
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        if ok:
            try:
                dm = workflow_host.decision_maker(self)
                gone = [i for name, n in map(desks.parse, numbers) if name == desks.SIA for i in picking.settle_items(dm, n)]
            except limits.ConfigError:
                gone = []  # approved even with a broken decision-maker channel; no channel means no inbox items
            except decision.Damaged as e:  # the approval stands: say so first
                return runs.EXIT_OK, f"{text}\n{e}"
            text += picking.settled_text(gone)
        return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text

    def inbox(self, as_json: bool = False, columns: int = 0) -> tuple[int, str]:
        """The decision maker's inbox: every item waiting for an answer or approval. as_json: the same, for a program.
        columns: how wide the terminal is that shows it, if one does. kernel/inbox.py makes all of it, ready to be shown."""
        try:
            dm = workflow_host.decision_maker(self)
        except limits.ConfigError as e:
            return runs.EXIT_REFUSED, str(e)
        return runs.EXIT_OK, json.dumps(inbox.records(self, dm)) if as_json else inbox.text(self, dm, columns)

    def triage(self) -> tuple[int, str]:
        """The decision maker's `sia triage`: the triage agent's running agreement rate with you, and the list of differences (ADR-0022)."""
        try:
            dm = workflow_host.decision_maker(self)
        except limits.ConfigError as e:
            return runs.EXIT_REFUSED, str(e)
        if not hasattr(dm, "stats_text"):
            return runs.EXIT_OK, ("SIA gives no first opinion now (decision_maker.triage is \"off\" in the Kernel config). With "
                                  "\"shadow\" it says what it would decide and you decide. With \"on\" it decides by "
                                  "itself, except what always goes to you.")
        return runs.EXIT_OK, dm.stats_text()

    def project(self, action: str, name: str | None, repo: str | None, check: str, branch: str) -> tuple[int, str]:
        """The decision maker's `sia project add <name> <owner/repo> --check "<command>"` / `sia project list` (ADR-0025)."""
        if action == "list":
            return runs.EXIT_OK, projects.list_text(self)
        if action == "queue":
            if not name or repo not in ("own", desks.SIA):
                return runs.EXIT_REFUSED, ("Not changed: write `sia project queue <name> own` (Orders in the project's own "
                                           "repository) or `... sia` (in SIA's repository).")
            ok, text = projects.set_queue(self, name, repo)
            return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text
        if action == "goal":
            if not (name and (repo or "").strip()):
                return runs.EXIT_REFUSED, "Not changed: write `sia project goal <name> \"what this project should become\"`."
            ok, text = projects.set_goal(self, name, repo)
            return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text
        if action == "line":
            if not name:
                return runs.EXIT_REFUSED, "Not changed: write `sia project line <name> <Line>` (without a Line it goes back to the home's default)."
            ok, text = projects.set_line(self, name, repo)
            return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text
        if action == "folder":
            if not name:
                return runs.EXIT_REFUSED, "Not changed: write `sia project folder <name> <your folder>` (without a folder SIA forgets it)."
            ok, text = projects.set_folder(self, name, repo)
            return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text
        if not (name and repo and check.strip()):
            return runs.EXIT_REFUSED, "Not registered: write `sia project add <name> <owner/repo> --check \"<command>\"`."
        ok, text = projects.add(self, name, repo, check, branch or "main")
        return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text

    def onboard(self, target: str | None, **how) -> tuple[int, str]:
        """The decision maker's `sia project onboard <owner/repo or folder>`: one command connects a project to SIA (kernel/onboard.py)."""
        return onboard.command(self, target, **how)

    def line(self, action: str, name: str | None) -> tuple[int, str]:
        """The decision maker's `sia line install <folder> / list / back <name>` (ADR-0030)."""
        if action == "list":
            return runs.EXIT_OK, projects.lines_text(self)
        if not name:
            return runs.EXIT_REFUSED, "Not changed: write `sia line install <folder>` or `sia line back <name>`."
        ok, text = line_packages.install_line(self, name) if action == "install" else line_packages.line_back(self, name)
        return (runs.EXIT_OK if ok else runs.EXIT_REFUSED), text

    def order_move(self, move: str, order: int | str, why: str = "") -> tuple[int, str]:
        """The decision maker's `sia order drop / hold / back / first <order>`, on GitHub and in the local queue."""
        return order_moves.command(self, move, order, why)

    def order(self, action: str, project: str | None = None, title: str = "", body_file: str | None = None) -> tuple[int, str]:
        """The decision maker's `sia order add / list`: open and list Orders in the local queue (github.kind is
        local). Opened Orders are not approved (ADR-0030)."""
        raw = self.config.raw()
        if (raw.get("github") or {}).get("kind") != "local":
            return runs.EXIT_REFUSED, ("This SIA's Orders are on GitHub: open and read them there. `sia order add` and `sia order list` "
                                       "are only for the local queue.")
        try:
            if action == "list":
                lines = [f"{d.show(i['number'])}  {'open' if i['state'] == 'open' else 'closed'}  "
                         f"{'approved  ' if (d.items.load().get(str(i['number'])) or {}).get('approved') else ''}{i['title']}"
                         for d in desks.every(self) for i in d.gh.list_issues()]
                return runs.EXIT_OK, "\n".join(lines) or "No Orders yet."
            p = projects.registered(self).get(project) if project else None
            if project and p is None:
                raise runs.Refused(f"No Order opened: project {project} is not registered (first `sia project add`).")
            if not (title or "").strip() or not body_file:
                raise runs.Refused("No Order opened: write `sia order add --title \"title\" --body-file file`.")
            try:
                body = Path(body_file).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                raise runs.Refused(f"No Order opened: the body file cannot be read ({e}).") from None
            desk = desks.named(self, project) if p and p.own_queue else desks.sia(self)
            labels = (f"{projects.LABEL_PREFIX}{project}",) if p and not p.own_queue else ()
            n = desk.gh.create_issue(title.strip(), body, labels=labels)
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        self.record.event("order_opened", None, **desk.ref(n))
        return runs.EXIT_OK, f"Opened: {desk.show(n)}. It is not approved yet; to approve it, write `sia approve {desk.show(n).lstrip('#')}`."

    def triage_note(self, number: int, agree: bool, text: str) -> tuple[int, str]:
        """The decision maker's `sia triage-note <number> agree|disagree "reason"`: correct one item's comparison; the statistics follow the correction."""
        text = (text or "").strip()
        try:
            dm = workflow_host.decision_maker(self)
            if not hasattr(dm, "correct"):
                raise runs.Refused("SIA gives no first opinion now (decision_maker.triage is off), so there is no comparison to correct.")
            if not text:
                raise runs.Refused("Not corrected: write a reason.")
            dm.correct(number, agree, text)
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        self.record.event("triage_corrected", None, number=number, agree=agree, note=text)
        return runs.EXIT_OK, f"Triage item {number} is now recorded as {'agreeing' if agree else 'disagreeing'} (marked as corrected in `sia triage`)."

    def overrule(self, number: int | str, text: str) -> tuple[int, str]:
        """The decision maker's `sia overrule <number> "reason"`: overrule one item the triage agent decided directly (ADR-0022).
        The number is the triage record's; for a project's own queue you can also write my-app#3, meaning its latest
        item decided directly and not yet overruled. If it approved: withdraw the approval and remove ready-for-agent;
        if it did not: approve and lock. Both leave a comment on the Order."""
        said = exactly_now()  # before the first look at GitHub, which can take long
        text = (text or "").strip()
        try:
            dm = workflow_host.decision_maker(self)
            if not hasattr(dm, "record_for"):
                raise runs.Refused("SIA decides nothing by itself now (decision_maker.triage is off), so there is nothing to overrule.")
            if not text:
                raise runs.Refused("Not overruled: write a reason (it becomes a comment on the Order).")
            if isinstance(number, str):
                mine = [r for r in dm.records() if r.get("ref") == number
                        and (r.get("final") or {}).get("by") == "triage" and not r.get("overruled")]
                if not mine:
                    raise runs.Refused(f"SIA decided nothing on {number} by itself that is not overruled yet (see the "
                                       "list at the end of `sia inbox`).")
                number = mine[-1]["number"]
            rec = next((r for r in dm.records() if r["number"] == number), None)
            if rec is None or (rec.get("final") or {}).get("by") != "triage":
                raise runs.Refused(f"SIA decided no item {number} by itself (see the list at the end of `sia inbox`).")
            if rec.get("overruled"):
                raise runs.Refused(f"Item {number} has already been overruled.")
            if rec["kind"] != "approval" or not triage.issue_text(rec):
                raise runs.Refused(f"Item {number} is an answer to a question, and the Run already works with it, so it "
                              "cannot be overruled. To change direction, add a request on that Order.")
            # A project's Order: take the repository from when triage decided it (as desks.of_run does), so a
            # registration changed to point elsewhere cannot touch the wrong Order.
            desk = desks.Desk(self, name=rec["project"], repo=rec["repo"]) if rec.get("ref") else desks.sia(self)
            n, gh = desk.number(rec), desk.gh
            issue = gh.get_issue(n)
            if rec["final"]["decision"] == "approve":
                desk.items.set_approved(n, False)
                done = f"The approval of {desk.show(n)} is withdrawn."
                try:
                    gh.remove_label(n, order_ops.READY)
                    gh.comment(n, f"The decision maker overruled SIA, which had approved this Order by itself: the approval is withdrawn. Reason: {text}")
                except desks.NotPrivate as e:  # the project repository may not be written now: the approval is withdrawn, so it is not dispatched
                    done += f" The label and comment were not written: {e}"
            else:
                if not desk.is_sia and desks.named(self, desk.name).repo.lower() != desk.repo.lower():
                    raise runs.Refused(f"{desk.show(n)} is in {desk.repo}, but project {desk.name}'s queue is not there now. Not overruled.")
                if issue is None or issue["state"] != "open":
                    raise runs.Refused(f"Not overruled: {order_ops.order_problem(desk, n, issue)}")
                order_ops.approve_and_lock(desk, n, "the decision maker overruled SIA, which had not approved it", rec["attempt"], note=text,
                                           said=said)
                gh.comment(n, f"The decision maker overruled SIA, which had not approved this Order: it is approved now. Reason: {text}")
                done = f"{desk.show(n)} is approved and locked."
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        dm.update(number, overruled={"note": text, "at": records_now()})
        self.record.event("triage_overruled", rec["attempt"], number=number, **desk.ref(n), note=text)
        return runs.EXIT_OK, f"Overruled item {number}: {done}"

    def reply(self, number: int, kind: str, text: str) -> tuple[int, str]:
        """The decision maker answers a question (kind="answer"), or approves / rejects a request ("accept" / "reject")."""
        said = exactly_now()  # before the first look at GitHub, which can take long
        try:
            if self.config.checked().parallel_attempts == 1:
                # In parallel the run lock is not taken: other Runs go on, and the answer only changes the decision maker's inbox (which has its own lock).
                self.lock(busy="Not recorded: SIA is running. Wait for it to stop, then answer.")
            dm = workflow_host.decision_maker(self)
            item = next((i for i in dm.open_items() if i["number"] == number), None)
            asker = next((a for a in self.runs.all() if item and a["id"] == item.get("attempt")), None)
            labels = self._refuse_if_lost(dm, item, asker, kind) if asker else None
            desk, order = desks.sia(self), picking.order_asked(item) if item and kind == "accept" else None
            if order and not desk.items.takes_yes(order, said):
                raise runs.Refused(f"Not recorded: {desks.taken_back(desk, order)}.")
            reply = dm.reply(number, kind, text, labels)
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        if asker and runs.is_pending(asker) and not runs.is_waiting(asker):
            reply += (f"\nRun {asker['number']}, which asked, is stopped part-way; the answer takes effect once it goes on. "
                      f"If it does not go on by itself, use `sia resume {asker['number']}`.")
        waiting = [a for a in self.runs.all() if runs.is_waiting(a)]
        if len(waiting) > 1:  # in parallel: about the Run this item came from
            mine = [a for a in waiting if not dm.open_items(a["id"])]
            for a in mine:
                reply += (f"\nEverything Run {a['number']} waited for is answered. If `sia serve` is running, it carries it on by itself; "
                          f"otherwise use `sia resume {a['number']}`.")
            return runs.EXIT_OK, reply
        left = dm.open_items(waiting[0]["id"]) if waiting else []
        if waiting and not left:
            reply += f"\nEverything Run {waiting[0]['number']} waited for is answered. Use `sia resume` to carry it on."
        elif left:
            reply += f"\nRun {waiting[0]['number']} still waits for {len(left)} items (see `sia inbox`)."
        return runs.EXIT_OK, reply

    def _refuse_if_lost(self, dm, item: dict, asker: dict, kind: str) -> list[str] | None:
        """An answer that would change nothing is refused before it is recorded, saying what to do instead. Returns the
        labels now on the Order asked about; None when there is none, or GitHub does not answer."""
        number, order, desk = item["number"], picking.order_asked(item), desks.Desk(self, retry=False)
        if order and picking.approved_since(desk, order, item["asked_at"]):
            picking.settle_items(dm, order)
            raise runs.Refused(f"Not recorded: #{order} was approved itself after item {number} asked, so the item needs no answer and has "
                               "left the inbox. " + (f"If it failed since, `sia approve {order}` has it done again." if kind == "accept" else
                                                     f"`sia order drop {order}` has SIA not do it."))
        if not runs.unfinished(asker) and not any(picking.reads_answer(asker, i["key"]) for i in dm.copies(item)):
            closed = asker.get("kind") != picking.KIND  # a round is asked about after its end too, so its record may only be behind
            if closed:
                dm.withdraw(asker["id"], number)
            raise runs.Refused(
                f"Not recorded: Run {asker['number']}, which asked, is over and nothing reads the answer to item {number}"
                + (" any more, so the item is closed. " if closed else ". ")
                + (f"Decide on Order #{order} itself: `sia approve {order}` has it done; `sia order drop {order}` turns it down."
                   if order else "If it still matters, say it in a new Order."))
        if order is None:
            return None
        try:
            issue = desk.gh.get_issue(order)
        except limits.ConfigError:
            return None  # GitHub does not answer now: the answer is recorded, and the dispatcher checks when it carries it out
        if kind == "accept":
            if issue and issue["state"] != "open":
                picking.settle_items(dm, order)
                raise runs.Refused(f"Not recorded: item {number} needs no answer any more and has left the inbox. "
                                   + order_ops.order_problem(desk, order, issue))
            if why := order_ops.why_not_approvable(desk, order, issue):
                raise runs.Refused(f"Not recorded: {why} `sia reject {number} \"reason\"` clears the item.")
            if picking.edited(item, issue):
                raise runs.Refused(f"Not recorded: the title or body of #{order} is not what item {number} shows. Read it on GitHub: "
                                   f"`sia approve {order}` approves it as it is now; `sia reject {number} \"reason\"` turns it down.")
        return sorted(issue["labels"]) if issue else None

    def preflight(self, cfg: limits.KernelConfig) -> None:
        self.runs.recover()
        for a in self.runs.all():
            if cfg.parallel_attempts > 1:
                # In parallel other Runs do not block a new one (ADR-0016): those waiting for the decision maker or stopped
                # part-way each hold their own Order; those still running (left by a dispatcher that exited by accident) are
                # taken over by the new dispatcher (#39).
                continue
            if runs.is_running(a):
                raise runs.Refused(f"SIA did not start a new Run: Run {a['number']} is still in progress.")
            if runs.is_pending(a):
                raise runs.Refused(f"SIA did not start a new Run: Run {a['number']} is stopped part-way. "
                              "Resume it with `sia resume` first, or abandon it with `sia abandon`.")
        ok, why, _ = login_check.gate(self, self.config.startable(self)[1])  # the login check before work starts (#22)
        if not ok:
            raise runs.Refused(why)

    def resume(self, number: int | None = None) -> tuple[int, str]:
        try:
            cfg, adapter = self.config.startable(self)
            try:
                self.lock()
            except runs.Refused:
                if cfg.parallel_attempts > 1:  # SIA is running (a resident serve): hand it to its dispatcher to resume
                    return pool.request_resume(self, number)
                raise
            self.runs.recover()
            if cfg.parallel_attempts > 1:
                return pool.resume(self, cfg, number)
            a = self.runs.pending(number)

            def asked(run_id: str) -> list[dict]:  # the decision maker is read only for a waiting Run
                return workflow_host.decision_maker(self).open_items(run_id)
            if not runs.ready_to_resume(a, asked):
                raise runs.Refused(f"Run {a['number']} still waits for the decision maker to answer {len(asked(a['id']))} items. "
                                   "Read and answer them with `sia inbox` first, then resume.")
        except (limits.ConfigError, runs.Refused) as e:
            return runs.EXIT_REFUSED, str(e)
        desks.take_up(self, a)
        self.record.event("resume_requested", a["id"], by="decision_maker")  # a `sia resume` the decision maker typed
        self.runs.resumed(a)
        code, text = landing.drive(self, a, cfg, adapter)
        return code, text + dispatch.settle(self, a, text)  # an Order serve started: once done, close it or mark it failed as serve does

    def abandon(self, number: int | None = None) -> tuple[int, str]:
        self.runs.recover()
        try:
            a = self.runs.pending(number, one=True)
        except runs.Refused as e:
            return runs.EXIT_REFUSED, str(e)
        left = self.give_up(a, "The decision maker abandoned this Run (`sia abandon`).",
                            "The decision maker chose to abandon this Run. The workspace is kept as it is.")
        return runs.EXIT_OK, attempt_text(a) + left

    def give_up(self, a: dict, why: str, reason: str) -> str:
        """Abandon a Run that is stopped part-way: `why` goes on its pull request, `reason` in its record. Returns what
        there is to say besides."""
        self.record.event("abandon_requested", a["id"])
        # Record it as abandoned first, then withdraw the inbox items: in parallel the dispatcher would carry it on on
        # seeing "all inbox items answered" (ADR-0016).
        publish.closed(self, a, why)
        if a.get("kind") == projects.KIND:
            project_flow.close_pr(self, a, why)
        self.runs.end_segment(a, runs.Finished.abandoned(reason))
        if a.get("kind") == picking.KIND:  # what a picking round asked still counts (picking.catch_up)
            return picking.still_asked(a)
        try:
            workflow_host.decision_maker(self).withdraw(a["id"])
        except limits.ConfigError:
            pass  # abandon even with a broken decision-maker channel; no channel means no inbox items
        except decision.Damaged as e:  # the Run is abandoned: say so first
            return f"\n\n{e}"
        return ""

    def stop(self) -> tuple[int, str]:
        """Stop every Run in progress (in parallel there can be more than one, ADR-0016)."""
        self.runs.recover()
        running = [a for a in self.runs.all() if runs.is_running(a)]
        if not running:
            return self._stop_idle_serve()
        for a in running:
            self.record.event("stop_requested", a["id"])
        self.stop_switch.parent.mkdir(parents=True, exist_ok=True)
        self.stop_switch.write_text(" ".join(a["id"] for a in running))
        if not self._see_stopped(running, runs.is_running):
            self.stop_switch.unlink(missing_ok=True)
        return runs.EXIT_OK, "\n\n".join(attempt_text(self.runs.get(a["id"])) for a in running)

    def stop_run(self, a: dict) -> dict:
        """Stop this one Run, whose Order the person holds: that is what its supervisor stops for (stop_requested).
        Nothing is left for the others, the service or the guard. Returns the Run as it is then."""
        self.record.event("stop_requested", a["id"])
        self._see_stopped([a], runs.in_work)
        return self.runs.get(a["id"])

    def _see_stopped(self, asked: list[dict], going: Callable[[dict], bool]) -> bool:
        """Wait for the supervisors of these Runs to stop them. False: one did not in time, and the Kernel ended it."""
        deadline = time.monotonic() + STOP_ACK_SECONDS
        while time.monotonic() < deadline:
            if not any(going(self.runs.get(a["id"])) for a in asked):
                return True
            time.sleep(sandbox_run.POLL_SECONDS)
        # The supervisor did not answer in time: the Kernel ends the agent process groups itself and wraps up as stopped.
        for a in (self.runs.get(a["id"]) for a in asked):
            if not going(a):
                continue
            self.kill_run(a)
            if runs.pid_alive(a.get("supervisor_pid")) and a.get("supervisor_pid") != a.get("starter_pid"):
                # starter_pid: the dispatcher has just made this Run and the supervisor has not taken over; it holds the run lock and must not be killed.
                try:
                    os.kill(a["supervisor_pid"], signal.SIGKILL)  # the supervisor is not a process group leader: end it by process
                except ProcessLookupError:
                    pass
            # A person's stop reason: written in Chinese while a Kernel older than ADR-0038 can be rolled back to (resuming.PERSON_STOP).
            self.runs.end_segment(a, runs.Paused.stopped("决定方叫停；内核进程没有按时回应，内核直接结束了所有智能体。"))
        return False

    def _stop_idle_serve(self) -> tuple[int, str]:
        """With no Run in progress, the stop is for the dispatcher that waits resident for new work (in parallel, #39)."""
        nothing = "No Run is in progress now; there is nothing to stop."
        try:
            parallel = self.config.checked().parallel_attempts
        except limits.ConfigError:
            return runs.EXIT_REFUSED, nothing
        if parallel <= 1 or not self.run_lock_held():
            return runs.EXIT_REFUSED, nothing
        self.record.event("stop_requested", None)
        self.stop_switch.parent.mkdir(parents=True, exist_ok=True)
        self.stop_switch.write_text("all")
        deadline = time.monotonic() + STOP_ACK_SECONDS
        while time.monotonic() < deadline:
            if not self.run_lock_held():
                return runs.EXIT_OK, "SIA has stopped: the `sia serve` waiting for new work has exited."
            time.sleep(sandbox_run.POLL_SECONDS)
        return runs.EXIT_REFUSED, "Stop requested, but the `sia serve` waiting for new work did not exit in time. Press Ctrl-C in its terminal."

    def run_lock_held(self) -> bool:
        """Whether another process holds the run lock (say, a serve waiting for new work). Only looks; does not take it."""
        f = self.kernel_dir / "supervisor.lock"
        if not f.exists():
            return False
        with open(f, "a") as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(probe, fcntl.LOCK_UN)
            return False

    def status(self) -> tuple[int, str]:
        code, text = self._status()
        why = self.config.why_unread()  # the dispatcher cannot read the config: said first, not in the middle of other status (#802)
        return code, (f"{self.config.UNREAD}. Reason: {why}\n\n" if why else "") + text + f"\n\n{kernels.about()}"

    def _status(self) -> tuple[int, str]:
        self.runs.recover()
        attempts = self.runs.all()
        queue = "\n".join(x for x in (self._config_text(), gates.pause_text(self), self._queue_text(attempts),
                                      self._moved_text(attempts), picking.status_line(self), projects.status_line(self),
                                      triage.status_line(self), resuming.status_line(self),
                                      keeper.status_line(self), kernel_gate.status_line(self)) if x)
        if not attempts:
            return runs.EXIT_OK, "\n\n".join(x for x in (
                "No Runs yet.", queue, self._gates_text(), candidate_checks.remote_status(self)) if x).strip()
        # Written now from the Run states (not read from summary.md): a summary an older Kernel wrote lacks the "old way, too high" note (#35).
        text = summary_text(attempts)
        plan = plan_usage.status_line(self.kernel_dir)  # how much of each program's plan is used now (#38, only shown to a person)
        head = "\n".join(x for x in (queue, self._gates_text(), *(desks.todo_text(d) for d in desks.every(self)), plan,
                                     candidate_checks.remote_status(self),
                                     agents.token_status(self.kernel_dir, self.config.raw())) if x)
        if head:
            text = text.replace("\n\n", "\n\n" + head + "\n\n", 1)  # after the totals at the top
        unpublished = publish.pending_text(self)
        return runs.EXIT_OK, (text + ("\n\n" + unpublished if unpublished else "")).rstrip()

    def _config_text(self) -> str:
        """Say so when the Kernel config is broken now."""
        try:
            config.check(self.config.file)
        except limits.ConfigError as e:
            why = limits.refusal_reason(e)
            return (f"The Kernel config has an error now: {why} The running SIA keeps the config from before the change; once "
                    "stopped, it can start again only after the fix. A Kernel switch waits for the fix too: until then, the "
                    "running SIA is not switched to a new Kernel.")
        return ""

    def _gates_text(self) -> str:
        """Whom the dispatch gates (ADR-0021) hold back now, and settings an old config has that are no longer used."""
        try:
            cfg = self.config.checked()
        except limits.ConfigError:
            return ""
        return "\n".join(x for x in (gates.status_lines(self, cfg, picking.gate(self)), *cfg.retired) if x)

    def pause(self, why: str = "") -> tuple[int, str]:
        """The decision maker's `sia pause ["why"]`: SIA starts nothing new. What is in work goes on."""
        gates.pause(self, brief(why.strip(), 500))
        return runs.EXIT_OK, gates.pause_text(self) + " What is in work goes on, and you can still answer and decide."

    def unpause(self) -> tuple[int, str]:
        """The decision maker's `sia unpause`: it ends their own pause (`sia pause`), and programs paused after failing in
        a row get work again (counting starts over now). A plan limit hit reopens by itself at its time and does not need it."""
        said = ["Your pause is over: SIA starts new work again" +
                ("." if self.run_lock_held() else " once it runs (`sia serve` starts it).")] if gates.end_pause(self) else []
        try:
            cfg = self.config.checked()
        except limits.ConfigError as e:
            return (runs.EXIT_OK if said else runs.EXIT_REFUSED), "\n".join([*said, str(e)])
        held = sorted(gates.failure_streak(self, cfg.pause_after_failures))
        picking_held = picking.waiting_for_a_person(self)  # picking stopping to wait for a person is a gate too (ADR-0024)
        if not held and not picking_held:
            return runs.EXIT_OK, "\n".join(said) or "No program is paused for failing in a row; nothing to reopen."
        for program in held + ([picking.KIND] if picking_held else []):
            self.record.event("dispatch_unpaused", None, program=program)  # first: see gates.clear
        gates.clear(self, held + ([picking.KIND] if picking_held else []))
        if held:
            names = ", ".join(supply.program(p).plain for p in held)
            said.append(f"Dispatch to {names} reopened (failures in a row are counted again from now). The running SIA dispatches at its next round.")
        if picking_held:
            said.append("SIA picks its own work again (the earlier rounds no longer count). When the queue is empty "
                        "and a slot is free, it starts a picking Run again.")
        return runs.EXIT_OK, "\n".join(said)

    def _queue_text(self, attempts: list[dict]) -> str:
        """In parallel (#39): how many slots are busy, and how many approved Orders wait for a slot. Not written when the parallel count is 1."""
        try:
            cfg = self.config.checked()
        except limits.ConfigError:
            return ""
        parallel = cfg.parallel_attempts
        if parallel <= 1:
            return ""
        busy = sum(1 for a in attempts if runs.is_running(a))
        # Orders with a Run at work, stopped or succeeded are not queued (a succeeded issue is closed, but its approval record stays).
        desk = desks.sia(self)
        taken = desks.on(desk, [a for a in attempts if runs.unfinished(a) or runs.is_succeeded(a)])
        items = desk.items.load()
        queued, held = [], []
        filed = workflow_host.filed_by(self)
        firsts = desk.items.firsts()
        for n, item in sorted(items.items(), key=lambda kv: order_queue.turn(firsts, int(kv[0]))):
            if not item.get("approved") or int(n) in taken:
                continue
            state, src = order_queue.source_state(self, int(n), item, filed)
            (held if state == "waiting" else queued).append((int(n), src))
        line = f"Slots: {busy} busy of {parallel}."
        team = None
        try:
            team = agents.from_config(cfg.agent)
            line += seats.status_line(team, projects.registry(self.config.raw())[0])
        except limits.ConfigError:
            pass
        if queued:
            line += f" Approved Orders waiting for a slot: {len(queued)} (" + ", ".join(f"#{n}" for n, _ in queued) + ")."
        elif not held:
            line += " No Orders are queued."
        if held:  # follow-up Orders: dispatched after the Run that proposed them is swapped in (#100)
            line += " Waiting for their source Run to be swapped in: " + ", ".join(f"#{n} (waits for Run {src['number']})" for n, src in held) + "."
        waiting = bool(queued or held)
        for desk in desks.own_queues(self):  # projects' own queues (ADR-0027)
            doing = desks.on(desk, [a for a in attempts if runs.unfinished(a)])
            firsts, items = desk.items.firsts(), desk.items.load()
            mine = [desk.show(n) for n in sorted(map(int, items), key=lambda n: order_queue.turn(firsts, n))
                    if items[str(n)].get("approved") and n not in doing]
            line += f"\n{desk.name}'s queue ({desk.repo}): " + (f"approved and queued, {len(mine)}: " + ", ".join(mine) if mine
                                                             else "nothing queued") + "."
            waiting = waiting or bool(mine)
        if team is not None and not busy and not waiting:
            line += f"\nNothing is running: {self._why_idle(cfg, team, attempts)}."
        return line

    def _moved_text(self, attempts: list[dict]) -> str:
        """The Orders the person holds, and those they put first."""
        on = {desks.where(a): a["number"] for a in attempts if runs.unfinished(a)}
        held, first = [], {}
        for d in desks.every(self):
            for n in (int(x) for x, rec in d.items.load().items() if rec.get("held")):
                run, arg = on.get((d.name, n)), d.show(n).lstrip("#")
                held.append(f"{d.show(n)} (" + (f"`sia resume {run}` goes on with Run {run}" if run else
                                                f"`sia approve {arg}` has it done") + ")")
            first |= {d.show(n): at for n, at in d.items.firsts().items() if (d.name, n) not in on}
        line = sorted(first, key=first.get, reverse=True)
        return "\n".join(x for x in ("You hold: " + ", ".join(held) + "." if held else "",
                                     "You put first: " + ", then ".join(line) + "." if line else "") if x)

    def _why_idle(self, cfg, team, attempts: list[dict]) -> str:
        """Why every slot is free while nothing is queued: what the dispatcher would stop at first."""
        if not self.run_lock_held():
            return "SIA is not running (`sia serve` starts it)"
        if gates.person_pause(self):
            return "you paused new work"
        try:
            self.config.startable(self)
        except limits.ConfigError as e:
            return str(e).rstrip(".")
        names = ", ".join(supply.program(p).plain for p in sorted(login_check.broken(self)))
        if names:
            return f"the login of {names} does not work"
        closed = {p: g for p, g in gates.paused(self, cfg, None).items() if p in team.programs}
        room = seats.room(self, cfg, team, (), ())
        if closed and (not room.can_start(closed) or room.new_seat(seats.SIA, closed) is None):
            return "no seat can take new work: " + "; ".join(g.why for g in closed.values())
        return picking.why_idle(self, attempts) or "picking starts a round once SIA has read the Orders on GitHub"

    # ------------------------------------------------------------ running a Run

    def _on_signal(self, signum=None, *_):
        self.signalled = signum or True  # Ctrl-C / closing the terminal / SIGTERM act like the stop switch; record which one (ADR-0033)

    def catch_stop_signals(self) -> None:
        """Stop the way `sia stop` does on Ctrl-C (SIGINT), the terminal closing (SIGHUP) and the system ending the
        process (SIGTERM). Only SIGTERM is not a person (ADR-0033). A SIGHUP that is ignored (`nohup`) stays ignored."""
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            if sig != signal.SIGHUP or signal.getsignal(sig) != signal.SIG_IGN:
                signal.signal(sig, self._on_signal)

    def works_on(self, a: dict) -> None:
        at = desks.where(a)
        self.driving = (desks.of_run(self, a), at[1]) if at else None
        if at:
            self.driving[0].items.begun(at[1], a["id"])

    def _held(self) -> bool:
        """The person holds the Order of the Run this process drives (kernel/order_moves.py)."""
        return self.driving is not None and self.driving[0].items.held(self.driving[1])

    def stop_requested(self) -> bool:
        return bool(self.signalled) or self.stop_switch.exists() or self._held()

    def stopped_by_service(self) -> bool:
        """This stop came from SIGTERM (the service manager restarting, shutdown), not a person (`sia stop`, Ctrl-C).
        On SIGTERM the dispatcher writes SERVICE_STOP into the stop switch; a signal the supervisor got itself comes first,
        and a person who holds the Order before that."""
        if self._held():
            return False
        if self.signalled:
            return self.signalled == signal.SIGTERM
        try:
            return self.stop_switch.read_text().strip() == SERVICE_STOP
        except OSError:
            return False

    # ------------------------------------------------------------ processes


