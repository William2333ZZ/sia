"""The guard's thin shell (ADR-0023): reads files in the home, acts on processes. All judgment is in logic.py.

    python3 <this folder> tick    --home <SIA home>   look once; roll back if needed (the scheduled job runs it every minute)
    python3 <this folder> stop    --home <SIA home>   hard stop: end all of this home's processes without any Kernel code,
                                                      and leave the "stopped" mark: while it is there, the guard rolls
                                                      nothing back and restarts nothing
    python3 <this folder> resume  --home <SIA home>   lift the "stopped" mark and resume guarding (only a person running
                                                      this command lifts it). After a stop (`stop` or `sia stop`) the
                                                      guard no longer rolls back by itself until a person runs it
    python3 <this folder> status  --home <SIA home>   what the guard has recorded and what it sees now
    python3 <this folder> install --home <SIA home>   copy itself to <home>/kernel/guard/ (run by a person or an outside session)
    python3 <this folder> launchd --home <SIA home>   print the scheduled job's config (print only, no install). It carries
                                                      the PATH and proxy variables of the shell that runs this command:
                                                      launchd starts processes with an empty environment, and the
                                                      dispatcher the guard restarts after a rollback inherits this one
                                                      (without it, git and gh are not found and GitHub cannot be
                                                      reached). So run it in the terminal you usually start `sia serve` in
    python3 <this folder> systemd --home <SIA home>   Linux: print the same job as a systemd user service and timer
                                                      (prints only, installs nothing; run it where you start `sia serve`)

With the guard installed, `stop` is the only way to make an emergency stop. A `kill -9` of the dispatcher by hand in
the trial period looks to the guard like the new Kernel crashed: it rolls back and restarts dispatch. (`sia stop` also
leaves the same "stopped" mark.)

Standard library only, and it never imports kernel: it runs whichever Kernel is broken.
The only Kernel files it reads or writes are these (if their format changes, change this list too):
  kernel/kernels/current.json (read; written on rollback), kernel/kernels.lock (held on rollback),
  kernel/supervisor.lock (probed only), kernel/state/attempts/*.json (read), kernel/state/keeper.json (read on a hard
  stop: the keeper's round in progress), kernel/records/events.jsonl (tail read, one line appended),
  kernel/state/dispatcher-heartbeat (its change time is read; with no such file the heartbeat is not watched).
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import logic  # noqa: E402  (logic.py in the same folder; found the same way once installed in the home)

EVENTS_TAIL_BYTES = 512 * 1024
# Who has a file open (the hard stop uses it to find who holds supervisor.lock)
LSOF = next((x for x in ("/usr/sbin/lsof", "/usr/bin/lsof") if os.path.exists(x)), "/usr/sbin/lsof")
# Environment variables written into the scheduled job: launchd starts processes with a bare environment, with no
# Homebrew PATH and no proxy, and the dispatcher the guard restarts after a rollback inherits exactly this. Only these
# names; a value holding a user name or password is not written.
JOB_ENV = ("PATH", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
           "http_proxy", "https_proxy", "all_proxy", "no_proxy")
TERM_WAIT_SECONDS = 5
START_WAIT_SECONDS = 5  # a restarted dispatcher that exits within this many seconds "did not start"
PROGRAM_FILES = ("__init__.py", "__main__.py", "logic.py")


class Paths:
    def __init__(self, home: Path) -> None:
        self.home = Path(os.path.realpath(home))
        k = self.home / "kernel"
        self.kernel = k
        self.store = k / "kernels"
        self.current = self.store / "current.json"
        self.switch_lock = k / "kernels.lock"
        self.run_lock = k / "supervisor.lock"
        self.attempts = k / "state" / "attempts"
        self.events = k / "records" / "events.jsonl"
        self.heartbeat = k / "state" / "dispatcher-heartbeat"
        self.keeper = k / "state" / "keeper.json"  # the keeper's (ADR-0026) round in progress is kept here, not with the Runs
        self.dir = k / "guard"
        self.state = self.dir / "state.json"
        self.config = self.dir / "config.json"
        self.alert = self.dir / "ALERT.md"
        self.log = self.dir / "guard.log"
        self.own_lock = self.dir / "guard.lock"
        self.dispatcher_log = self.dir / "dispatcher.log"
        self.crash = self.dir / "last-crash"  # the last "the guard itself failed" message: one alert per error
        self.last_stop = self.dir / "last-stop.json"  # the last hard stop, and when resume lifted its mark: the Kernel reads from it which Runs that stop ended
        self.restarted = None  # the dispatcher restarted in this check
        self.stopped = self.dir / "stopped"  # the mark a hard stop leaves: while it is there, the guard rolls nothing back and restarts nothing


def _json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _say(p: Paths, text: str) -> None:
    print(text, flush=True)
    p.dir.mkdir(parents=True, exist_ok=True)
    with open(p.log, "a", encoding="utf-8") as f:
        f.write(f"{_now_text()} {text}\n")


def _lock_held(path: Path) -> bool:
    if not path.exists():
        return False
    with open(path, "a") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(probe, fcntl.LOCK_UN)
    return False


# Every process: BSD ps on macOS; procps on Linux, which says it in System V form (ADR-0039, unverified there).
PS_ALL = ("/bin/ps", "-eo") if sys.platform == "linux" else ("/bin/ps", "-axo")


def _as_here(p: Paths, text: str) -> str:
    """A command line or a folder, with this home written as p.home, the text that logic.py looks for. It holds the home as
    somebody typed it or as the disk has it. A Mac's disk takes /users/me/SIA for /Users/me/sia, and a letter with its accent
    for the two signs that some programs write. On Linux those are other folders."""
    if sys.platform == "linux":
        return text

    def here(m: re.Match) -> str:
        try:
            return str(p.home) if os.path.samefile(m[0], p.home) else m[0]
        except OSError:
            return m[0]
    home, text = (unicodedata.normalize("NFC", x) for x in (str(p.home), text))
    return re.sub(re.escape(home), here, text, flags=re.IGNORECASE)


def _told(argv: list[str], timeout: float | None = None) -> list[str]:
    """The lines that ps or lsof prints. Where no language is set, as for a scheduled job, they spell a letter such as an e with
    an accent, or a Chinese one, as a code. So one is set for them."""
    env = {**os.environ, "LC_ALL": "C.UTF-8" if sys.platform == "linux" else "en_US.UTF-8"}
    return subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=timeout).stdout.splitlines()


def _ps(p: Paths) -> list[tuple[int, str]]:
    """Every process: [(process id, command line)]."""
    return [(pid, _as_here(p, command)) for pid, command in logic.parse_ps(_told([*PS_ALL, "pid=,command="]))]


def _folders(p: Paths) -> dict[int, str] | None:
    """{process id: the folder it works in}, for each process of this user, so this one too. None if it cannot be found out."""
    try:
        lines = _told([LSOF, "-a", "-d", "cwd", "-Fn", "-u", str(os.getuid())], 5)
    except (OSError, subprocess.SubprocessError):
        return None
    return {pid: _as_here(p, folder) for pid, folder in logic.parse_folders(lines).items()} or None


def _pgids() -> dict[int, int]:
    r = subprocess.run([*PS_ALL, "pid=,pgid="], capture_output=True, text=True)
    return logic.parse_pgids(r.stdout.splitlines())


def _attempts(p: Paths) -> list[dict]:
    out = []
    for f in sorted(p.attempts.glob("*.json")) if p.attempts.is_dir() else []:
        a = _json(f, None)
        if isinstance(a, dict) and isinstance(a.get("number"), int) and isinstance(a.get("status"), str):
            out.append(a)
    return out


def _keeper_round(p: Paths) -> list[dict]:
    """The keeper's round in progress, shaped like a Run, ended together on a hard stop. It is a separate Kernel
    process with no bin/sia on its command line, and it is not in the Run records: unless found on its own, it and its
    instance would outlive a hard stop. Who is ended is still decided by stop_targets from the command line."""
    st = _json(p.keeper, None)
    r = st.get("running") if isinstance(st, dict) else None
    if not isinstance(r, dict):
        return []

    def number(v):
        return v if isinstance(v, int) and not isinstance(v, bool) else None
    return [{"status": "running", "supervisor_pid": number(r.get("pid")), "agent_pgid": number(r.get("agent_pgid"))}]


def _events_tail(p: Paths) -> list[dict]:
    try:
        with open(p.events, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - EVENTS_TAIL_BYTES))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue  # the first line, read from mid-line, or a broken line
        if isinstance(e, dict):
            out.append(e)
    return out


def _written(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def observe(p: Paths, now: float) -> dict:
    # The Runs before the Kernel in use: one that a new Kernel starts in between is new to the next look, which sees the switch
    runs = [{"number": a["number"], "kernel": a.get("kernel"), "status": a["status"], "phase": a.get("phase")} for a in _attempts(p)]
    cur = _json(p.current, {})
    current = cur.get("current") if isinstance(cur, dict) else None
    stored = sorted(d.name for d in p.store.iterdir() if (d / "bin" / "sia").is_file()) if p.store.is_dir() else []
    alive = _lock_held(p.run_lock) or bool(logic.dispatcher_pids(_ps(p), str(p.home), os.getpid()))
    try:
        beat = now - p.heartbeat.stat().st_mtime
    except OSError:
        beat = None
    return {"current": current if isinstance(current, str) else None, "stored": stored, "dispatcher_alive": alive,
            "reexec_pending_age": logic.reexec_pending_age(_events_tail(p), current, now) if current else None,
            "heartbeat_age": beat, "stopped": p.stopped.exists(), "began_after_stop": _written(p.run_lock) > _written(p.stopped), "runs": runs}


def _config(p: Paths) -> dict:
    """Thresholds: the defaults, plus what <home>/kernel/guard/config.json says (only numbers greater than 0)."""
    raw = _json(p.config, {})
    cfg = dict(logic.DEFAULTS)
    for key in cfg:
        v = raw.get(key) if isinstance(raw, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            cfg[key] = v
    return cfg


# ---------------------------------------------------------------- the parts that act

def apply_rollback(p: Paths, action: dict) -> bool:
    """Point the current Kernel back at action["to"], holding the Kernel switch lock. If the current one is no
    longer action["from"] (someone just switched), do nothing."""
    p.switch_lock.parent.mkdir(parents=True, exist_ok=True)
    with open(p.switch_lock, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        st = _json(p.current, None)
        if not isinstance(st, dict) or st.get("current") != action["from"]:
            return False
        st.update(current=action["to"], previous=action["from"], pending=None, switched_at=time.time(),
                  guard={"rolled_back_from": action["from"], "why": action["why"], "at": _now_text()})
        _write(p.current, st)
    line = {"time": _now_text(), "event": "guard_rolled_back", "attempt": None, "kernel": action["to"],
            "previous": action["from"], "reason": action["why"]}
    p.events.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p.events, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (json.dumps(line, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)
    return True


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a process that exited and was not yet reaped by its parent does not count as alive
        return os.waitpid(pid, os.WNOHANG) == (0, 0)
    except ChildProcessError:
        r = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
        return bool(r.stdout.strip()) and not r.stdout.strip().startswith("Z")


def end_processes(pids: list[int], pgids: list[int]) -> None:
    """Ask them politely to end, wait a few seconds, then end the ones still there."""
    def send(sig) -> None:
        for g in pgids:
            try:
                os.killpg(g, sig)
            except (ProcessLookupError, PermissionError):
                pass
        for pid in pids:
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    send(signal.SIGTERM)
    deadline = time.monotonic() + TERM_WAIT_SECONDS
    while time.monotonic() < deadline and any(_alive(x) for x in (*pids, *pgids)):
        time.sleep(0.1)
    send(signal.SIGKILL)


def apply_restart(p: Paths, kernel: str) -> bool:
    """End the dispatcher still running (it may run the broken Kernel) and restart dispatch from the Kernel kernel. Runs
    in progress are untouched: the new dispatcher takes them over. Right after the start, look at the "stopped" mark
    once more: if someone stopped everything in that short gap, end the one just started and return False."""
    end_processes(logic.dispatcher_pids(_ps(p), str(p.home), os.getpid()), [])
    p.dir.mkdir(parents=True, exist_ok=True)
    with open(p.dispatcher_log, "a") as log:
        proc = subprocess.Popen([sys.executable, str(p.store / kernel / "bin" / "sia"), "--home", str(p.home), "serve"],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                cwd=str(p.home))
    p.restarted = proc
    if p.stopped.exists():
        end_processes([proc.pid], [proc.pid])
        try:
            proc.wait(timeout=TERM_WAIT_SECONDS + 5)
        except subprocess.TimeoutExpired:
            pass
        return False
    return True


def why_it_left(p: Paths) -> str:
    """If the dispatcher just started from the Kernel rolled back to exited by itself within a few seconds: its last
    words (say, a wrong Kernel config, refused to start). Not when another one works: the service may start its own
    faster, and the second finds the lock taken."""
    if p.restarted is None:
        return ""
    try:
        p.restarted.wait(timeout=START_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        return ""
    if _lock_held(p.run_lock):
        return ""
    try:
        said = p.dispatcher_log.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        said = ""
    return said[-500:] or f"exit code {p.restarted.returncode}, and it said nothing"


def apply_alert(p: Paths, text: str) -> None:
    p.dir.mkdir(parents=True, exist_ok=True)
    with open(p.alert, "a", encoding="utf-8") as f:
        f.write(f"## {_now_text()}\n\n{text}\n\n")


# ---------------------------------------------------------------- commands

def cmd_tick(p: Paths) -> int:
    p.dir.mkdir(parents=True, exist_ok=True)
    with open(p.own_lock, "a") as own:
        try:
            fcntl.flock(own, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # the last check has not finished
        state = _json(p.state, None)
        now = time.time()
        if not logic.well_formed(state):
            # A file that cannot be read: keep it for a person and alert; below, treat it as "no record" (no Kernel counts
            # as good, no rollback)
            if p.state.exists():
                broken = p.state.with_name(f"state.json.broken-{int(now)}")
                os.replace(p.state, broken)
                text = f"The guard's state file cannot be read; it was moved to {broken.name}. The \"last good\" Kernel it recorded can no longer be used."
                apply_alert(p, text)
                _say(p, text)
            state = {}
        state, actions = logic.tick(state, observe(p, now), now, _config(p))
        # Speak and record by what really happened: did_roll is whether it really rolled back, restarted whether dispatch really started.
        go, did_roll, restarted = True, False, None
        for a in actions:
            if a["do"] == "log":
                _say(p, a["text"])
            elif not go:
                continue  # no rollback (or a stop seen before it): skip the rest; the next check judges afresh
            elif a["do"] == "rollback":
                if p.stopped.exists():
                    # Look at the "stopped" mark once more before acting: someone stopped everything after this check began (stop does not wait for this lock).
                    _say(p, "Someone stopped everything after this check began (the \"stopped\" mark is there): no rollback, no dispatch restart")
                    go = False
                    continue
                go = did_roll = apply_rollback(p, a)
                _say(p, f"Rolled back: {a['from']} -> {a['to']} ({a['why']})" if go
                     else f"Did not roll back: the current Kernel is no longer {a['from']}; someone just switched it")
            elif a["do"] == "restart_dispatcher":
                if p.stopped.exists():
                    restarted = False
                    _say(p, "Rolled back, but someone stopped everything (the \"stopped\" mark is there): dispatch not restarted")
                else:
                    restarted = apply_restart(p, a["kernel"])
                    _say(p, f"Restarted dispatch from {a['kernel']}" if restarted
                         else "Saw the \"stopped\" mark right after starting dispatch (someone stopped everything): ended it, no restart")
            elif a["do"] == "alert":
                text = a["if_not_restarted"] if restarted is False and a.get("if_not_restarted") else a["text"]
                left = why_it_left(p) if restarted else ""
                if left:
                    text += f"\n\n**But the restarted dispatcher exited again at once; nothing is dispatching now.** It said: {left}"
                apply_alert(p, text)
                _say(p, text)
        if go:
            if did_roll and restarted is False and isinstance(state.get("tripped"), dict):
                state["tripped"] = {**state["tripped"], "restarted": False}  # the rollback happened; the restart did not
            _write(p.state, state)
    return 0


STOP_LOCK_WAIT_SECONDS = 10


def cmd_stop(p: Paths) -> int:
    # Order: leave the "stopped" mark first (a later check that sees it does nothing; stop goes on even if it cannot be
    # written) -> wait for the guard's own lock, about 10 seconds at most (let a check in progress finish; stop goes on
    # if it cannot get it, an emergency stop must not hang on a lock) -> end the processes and confirm they are gone ->
    # only then remove the heartbeat file.
    marked = True
    try:
        p.dir.mkdir(parents=True, exist_ok=True)
        _write(p.stopped, {"at": _now_text(), "by": "guard stop"})
    except OSError:
        marked = False
    own = locked = None
    try:
        own = open(p.own_lock, "a")
        deadline = time.monotonic() + STOP_LOCK_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(own, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.2)
    except OSError:
        pass
    by_lock: list[int] = []
    try:
        works_in = _folders(p)
        t = logic.stop_targets(_attempts(p) + _keeper_round(p), _ps(p), str(p.home), os.getpid(), _pgids(), works_in)
        end_processes(t["pids"], t["pgids"])
        deadline = time.monotonic() + TERM_WAIT_SECONDS
        while time.monotonic() < deadline and any(_alive(x) for x in (*t["pids"], *t["pgids"])):
            time.sleep(0.1)
        # The command line cannot find them all: a dispatcher started with a relative path, a symbolic link or an
        # environment variable for the home has no home on its command line. So also look at the lock: if someone
        # still holds it, a dispatcher or supervisor is alive. End it if it can be found; if not, say plainly the stop is incomplete.
        if _lock_held(p.run_lock):
            by_lock = _lock_holders(p.run_lock, _ps(p))
            end_processes(by_lock, [])
            deadline = time.monotonic() + TERM_WAIT_SECONDS
            while time.monotonic() < deadline and _lock_held(p.run_lock):
                time.sleep(0.1)
        still = _lock_held(p.run_lock)
        if not still:
            p.heartbeat.unlink(missing_ok=True)
    finally:
        if own is not None:
            own.close()
    pids = sorted({*t["pids"], *by_lock})
    n = len(pids) + len(t["pgids"])
    text = (f"Hard stop: ended {n} processes or process groups of this home (processes {pids}, agent process groups {t['pgids']}). "
            "Every Run's workspace is kept; the next sia command records them as \"stopped\", and they can be resumed." if n
            else "Hard stop: it found no process of this home.")
    if by_lock:
        text += f" Of them, {by_lock} were found by the lock they held (their command line has no home)."
    if still:
        text += (f"\n**Not fully stopped**: {p.run_lock} is still held, so a dispatcher or supervisor is still alive, but "
                 "neither the command line nor the lock found it (it was most likely started with a relative path, a "
                 "symbolic link or an environment variable for the home). A person finds it with `ps` and ends it; "
                 "from now on start `sia serve` with `--home <the home's absolute real path>`.\n")
    if t["unsure"]:
        text += (f"\n**Left alone**: process groups {t['unsure']}. The state file records them as agent process groups, "
                 "but their leaders are gone and no process in them has this home on its command line or works in it, so they "
                 "may belong to someone else now. A person checks with `ps -axo pid,pgid,command`.\n")
    if works_in is None:
        text += (f"\n**Perhaps not all**: {LSOF} did not say in which folder each program works, so an agent whose Run's process had "
                 "died before may still be at work. A person looks for it with `ps -axo pid,pgid,command`.\n")
    text += (" Left the \"stopped\" mark: from now on the guard rolls nothing back and restarts nothing until someone runs resume." if marked
             else " Note: the \"stopped\" mark was not written, so the guard's next check may restart dispatch. Check " + str(p.stopped) + ".")
    if not locked:
        text += " (Did not get the guard's own lock, so it stopped without waiting for the check in progress to finish.)"
    try:
        _say(p, text)
    except OSError:
        print(text, flush=True)
    return 1 if still or t["unsure"] or works_in is None else 0


def _lock_holders(lock: Path, rows: list[tuple[int, str]]) -> list[int]:
    """Who has this lock open (lsof). The guard's own processes do not count (it opens the lock too when it probes). Empty if it cannot be found out."""
    try:
        r = subprocess.run([LSOF, "-t", "--", str(lock)], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    command = dict(rows)
    out = []
    for word in r.stdout.split():
        if word.isdigit() and int(word) != os.getpid() and not logic._is_guard(command.get(int(word), "")):
            out.append(int(word))
    return sorted(set(out))


def cmd_resume(p: Paths) -> int:
    with open(p.own_lock, "a") as own:
        fcntl.flock(own, fcntl.LOCK_EX)
        was = p.stopped.exists()
        mark = _json(p.stopped, None)
        mark = mark if isinstance(mark, dict) else {}
        if was and mark.get("by") != "sia stop":  # that one ends its Runs itself, and hides no hard stop that came before it
            _write(p.last_stop, {"at": mark.get("at"), "resumed_at": _now_text()})
        p.stopped.unlink(missing_ok=True)
    _say(p, "Lifted the \"stopped\" mark; the guard is back." if was else "There was no \"stopped\" mark.")
    return 0


def cmd_status(p: Paths) -> int:
    if p.stopped.exists():
        print("Stopped: the emergency stop's mark is still there, so the guard rolls nothing back and restarts nothing now (lift it with resume).")
    print(json.dumps({"state": _json(p.state, logic.new_state()), "now": observe(p, time.time()),
                      "config": _config(p)}, ensure_ascii=False, indent=1))
    return 0


def cmd_install(p: Paths) -> int:
    if HERE == p.dir:
        print("This is already the installed copy.")
        return 0
    p.dir.mkdir(parents=True, exist_ok=True)
    for name in PROGRAM_FILES:
        shutil.copy2(HERE / name, p.dir / name)
    if sys.platform == "linux":
        print(f"The guard is copied to {p.dir}.\n"
              f"One more step changes a system setting, so a person or an outside session does it: save what "
              f"`{sys.executable} {p.dir} systemd --home {p.home}` prints as the two files it names, and enable the "
              "timer as it says, so the guard runs every minute. Its emergency stop finds the dispatcher with lsof: "
              "install it if it is missing (Debian and Ubuntu: sudo apt-get install lsof).")
        return 0
    print(f"The guard is copied to {p.dir}.\n"
          f"One more step (it changes a system setting, so a person or an outside session does it): save what "
          f"`{sys.executable} {p.dir} launchd --home {p.home}` prints as a .plist under ~/Library/LaunchAgents/ and "
          "load it, so it runs every minute.")
    return 0


def _job_env() -> dict[str, str]:
    """The variables of JOB_ENV this terminal has, for the scheduled job: none whose value carries a user name or a
    password (said on stderr), none with a control character."""
    env = {}
    for name in JOB_ENV:
        value = os.environ.get(name, "")
        if not value or any(ord(c) < 32 for c in value):
            continue
        if name != "PATH" and name.upper() != "NO_PROXY" and "@" in value:
            print(f"Note: the value of {name} holds a user name or password, so it was not written into the scheduled job. "
                  "A person can add it if needed.", file=sys.stderr)
            continue
        env[name] = value
    return env


def _tick_argv(p: Paths) -> list[str]:
    return [sys.executable, str(p.dir), "tick", "--home", str(p.home)]


def cmd_launchd(p: Paths) -> int:
    label = "sia.guard." + "".join(c if c.isalnum() else "-" for c in str(p.home)).strip("-")
    args = _tick_argv(p)
    def xml(text: str) -> str:
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    items = "\n".join(f"    <string>{xml(a)}</string>" for a in args)
    env = _job_env()
    env_items = "\n".join(f"    <key>{xml(k)}</key>\n    <string>{xml(v)}</string>" for k, v in env.items())
    print(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{label}</string>
  <key>ProgramArguments</key>
  <array>
{items}
  </array>
  <key>EnvironmentVariables</key>
  <dict>
{env_items}
  </dict>
  <key>StartInterval</key>
  <integer>60</integer>
  <key>RunAtLoad</key>
  <true/>
</dict>
</plist>""")
    return 0


def systemd_units(p: Paths, env: dict[str, str]) -> tuple[str, str, str]:
    """Linux: the guard's job as a systemd user service and timer, the same job launchd runs (cmd_launchd): one tick
    at once and then every 60 seconds, with env. (the unit name, the service file's text, the timer file's text)."""
    name = "sia-guard-" + "".join(c if c.isascii() and c.isalnum() else "-" for c in str(p.home)).strip("-")

    def spec(text: str) -> str:  # systemd expands % specifiers in every setting, and $VARS in ExecStart
        return text.replace("%", "%%")

    def quoted(text: str) -> str:
        return '"' + spec(text.replace("\\", "\\\\").replace('"', '\\"')) + '"'
    service = "\n".join((
        "[Unit]",
        f"Description=SIA guard for {spec(str(p.home))}",
        "",
        "[Service]",
        "Type=oneshot",
        "ExecStart=" + " ".join(quoted(a).replace("$", "$$") for a in _tick_argv(p)),
        *(["Environment=" + " ".join(quoted(f"{k}={v}") for k, v in env.items())] if env else []),
        # A dispatcher the guard restarts (apply_restart, its own session) outlives the tick, as under launchd.
        "KillMode=process",
        "",
    ))
    timer = "\n".join((
        "[Unit]",
        f"Description=Run the SIA guard every minute for {spec(str(p.home))}",
        "",
        "[Timer]",
        "OnActiveSec=0",
        "OnUnitActiveSec=60s",
        "AccuracySec=1s",
        "",
        "[Install]",
        "WantedBy=timers.target",
        "",
    ))
    return name, service, timer


def cmd_systemd(p: Paths) -> int:
    for what, path in (("The SIA home", str(p.home)), ("This Python", sys.executable)):
        if any(ord(c) < 32 or ord(c) == 127 for c in path):
            print(f"{what} has a control character (such as a newline) in its path, which a systemd unit file cannot "
                  f"hold: {path!r}. Nothing was printed; use a path without one.", file=sys.stderr)
            return 2
    name, service, timer = systemd_units(p, _job_env())
    where = "~/.config/systemd/user"
    print(f"# Save as {where}/{name}.service\n{service}"
          f"# Save as {where}/{name}.timer\n{timer}"
          f"# Then run once: systemctl --user daemon-reload && systemctl --user enable --now {name}.timer\n"
          f"# So it also runs while nobody is logged in: loginctl enable-linger {os.environ.get('USER', '<user>')}")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="sia-guard", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=logic.GUARD_COMMANDS)
    ap.add_argument("--home", required=True, help="SIA home")
    args = ap.parse_args(argv)
    p = Paths(Path(args.home))
    try:
        return COMMANDS[args.cmd](p)
    except Exception as e:  # the guard itself hit an error it did not expect: it must not crash quietly every minute. Alert (once per error), exit as failed
        text = (f"The guard itself failed ({args.cmd}: {e.__class__.__name__}: {str(e)[:300]}) and did nothing this time. "
                "While this error lasts it is not guarding: nothing is rolled back if something goes wrong. A person reads " + str(p.log) + ".")
        try:
            if _json(p.crash, None) != text:
                apply_alert(p, text)
                _write(p.crash, text)
            _say(p, text)
        except OSError:
            print(text, flush=True)
        return 1


COMMANDS = {"tick": cmd_tick, "stop": cmd_stop, "resume": cmd_resume, "status": cmd_status,
            "install": cmd_install, "launchd": cmd_launchd, "systemd": cmd_systemd}


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
