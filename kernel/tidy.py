"""Delete the copies that Runs which succeeded and ended long ago keep (protected Kernel).

A Run that succeeded and is over keeps copies nothing reads again: `work/<Run>` and `work/<Run>-<something>`, the
homes of its programs in `run/<Run>`, and its baselines in `kernel/state/baselines/<Run>` and
`kernel/state/baselines/<Run>-<something>`. They go by themselves once the Run ended more than 14 days ago
(`by_itself`): the process of each Run looks for them last of all, and so does the dispatcher when the disk is too full
to start one. `sia tidy [--days N] [--yes]` does it at once, also for another number of days.
Both go by each Run's record and the `attempt_ended` event in the delivery record: more than N days old, succeeded,
and over (`runs.unfinished`). Records, logs and everything else stay, so `sia status`, the page and the keeper still
know what they did. A folder without a record stays, and so does a link; inside a deleted folder a link goes as a
link and is never followed (`launcher._remove_tree`).
The command says how many of those Runs still have copies and how much space they take, asks once, and deletes after
a y. With no terminal and no --yes it says what it would delete, deletes nothing and ends with 2. A folder it cannot
delete is named at the end with the reason; the others go and the command ends with 1.
"""

from __future__ import annotations

import contextlib
import json
import os
import stat
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from kernel import launcher, runs
from kernel.records import brief

DEFAULT_DAYS = 14
# By itself. Meanwhile the process of a Run holds its seat, or the dispatcher does nothing else: in the trial of a new Kernel
# the guard takes ten minutes of that for a fault (guard/logic.py heartbeat_stale_seconds). The next look deletes the rest.
AT_MOST_SECONDS = 60
MOST_NAMED = 10  # Runs, the largest: a home has hundreds, and what is asked has to stay on the screen
_OPEN_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _moment(text) -> float | None:
    """The time of an event's time field, or None when it cannot be read."""
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _ended(k) -> dict[str, float]:
    """{Run id: when its attempt_ended event says it ended}, from the delivery record."""
    f = k.kernel_dir / "records" / "events.jsonl"
    if not f.is_file():
        return {}
    out = {}
    with open(f, encoding="utf-8", errors="replace") as lines:  # one at a time: the record only grows
        for line in lines:
            if '"attempt_ended"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("event") == "attempt_ended" and isinstance(e.get("attempt"), str):
                at = _moment(e.get("time"))
                if at is not None:
                    out[e["attempt"]] = at
    return out


def _named(name: str, run_id: str, *, before: bool) -> bool:
    """Whether name belongs to run_id: <Run> or <Run>-<something>; work keeps <Run>-before-<time>."""
    if name == run_id:
        return True
    if not name.startswith(run_id + "-") or len(name) == len(run_id) + 1:
        return False
    return not (before and name.startswith(run_id + "-before-"))


def _entries(parent: Path) -> tuple[list[os.DirEntry], str]:
    """(entries of parent, why not): a missing parent, a link or another file has none and no error."""
    try:
        if not stat.S_ISDIR(parent.lstat().st_mode):
            return [], ""
        with os.scandir(parent) as it:
            return list(it), ""
    except FileNotFoundError:
        return [], ""
    except OSError as e:
        return [], e.strerror or str(e)


def _match(name: str, ids: dict, before: bool) -> str | None:
    """The eligible Run id that name belongs to: <Run> or <Run>-<something>; none for another's or a kept one."""
    if name in ids:
        return name
    parts = name.split("-")
    for i in range(len(parts) - 1, 1, -1):
        run_id = "-".join(parts[:i])
        if run_id in ids:
            return run_id if _named(name, run_id, before=before) else None
    return None


PARENTS = (("work", False, True), ("run", True, False), ("kernel/state/baselines", False, False))


def _select(k, days: float) -> tuple[list, list[str]]:
    """(targets, problems): targets are (Run, [(folder, its path under the home)]); problems are lines for the parent
    folders that cannot be listed, so copies under them stay."""
    ended, since = _ended(k), time.time() - days * 86400
    eligible = {a["id"]: a for a in k.runs.all()
                if runs.is_succeeded(a) and not runs.unfinished(a)
                and a["id"] in ended and ended[a["id"]] < since}
    if not eligible:
        return [], []
    found = {run_id: [] for run_id in eligible}
    problems = []
    for rel, exact, before in PARENTS:
        entries, why = _entries(k.home / rel)
        if why:
            problems.append(f"{rel}: {why} (cannot be listed, so copies under it stay)")
            continue
        for entry in entries:
            run_id = entry.name if exact else _match(entry.name, eligible, before)
            if run_id not in eligible:
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError as e:
                problems.append(f"{rel}/{entry.name}: {e.strerror or str(e)} (cannot be read, so it stays)")
                continue
            if is_dir:
                found[run_id].append(Path(entry.path))
    targets = []
    for run_id, a in eligible.items():
        folders = sorted(found[run_id])
        if folders:
            targets.append((a, [(p, p.relative_to(k.home).as_posix()) for p in folders]))
    return sorted(targets, key=lambda x: x[0]["number"]), problems


def _size(folder: Path) -> int:
    """Bytes of the regular files under folder, following no link."""
    total, todo = 0, [folder]
    while todo:
        here = todo.pop()
        try:
            with os.scandir(here) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    todo.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                pass
    return total


def _amount(n: int) -> str:
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def _remove(folder: Path) -> str | None:
    """Delete folder with launcher._remove_tree. None when it is already gone, "" when deleted, else why not."""
    try:
        fd = os.open(folder.parent, _OPEN_DIR)
    except FileNotFoundError:
        return None
    except OSError as e:
        return str(e)
    try:
        launcher._remove_tree(fd, folder.name)
    except FileNotFoundError:
        return None
    except OSError as e:
        return str(e)
    finally:
        os.close(fd)
    return ""


@dataclass
class _Gone:
    """What was deleted so far, and what could not be."""
    runs: set[str] = field(default_factory=set)
    folders: int = 0
    freed: int = 0
    stayed: list[str] = field(default_factory=list)

    def take(self, run_id: str, folder: Path, rel: str, size: int) -> None:
        why = _remove(folder)
        if why:
            self.stayed.append(f"{rel}: {why}")
        elif why is not None:
            self.runs.add(run_id)
            self.folders, self.freed = self.folders + 1, self.freed + size


def by_itself(k) -> None:
    """Delete what `sia tidy --yes` would. A stop or AT_MOST_SECONDS ends it before the next folder, and the next look deletes the
    rest. Nothing is raised, as neither the outcome of a Run nor the dispatcher may depend on it: what went and what stayed is
    recorded."""
    gone = _Gone()
    try:
        targets, problems = _select(k, DEFAULT_DAYS)
        gone.stayed += problems
        until = time.monotonic() + AT_MOST_SECONDS
        for run_id, folder, rel in ((a["id"], *x) for a, folders in targets for x in folders):
            if k.stop_requested() or time.monotonic() > until:
                break
            gone.take(run_id, folder, rel, _size(folder))
    except Exception as e:  # noqa: BLE001 -- whatever is wrong with an old Run must not change the outcome of this one
        gone.stayed.append(repr(e))
    if gone.folders or gone.stayed:
        with contextlib.suppress(Exception):
            k.record.event("old_copies_deleted", None, runs=len(gone.runs), folders=gone.folders, freed_bytes=gone.freed,
                           stayed=[brief(x) for x in gone.stayed[:20]])


def _delete(targets) -> tuple[int, str]:
    print("Deleting them. Ctrl+C stops it.", flush=True)
    gone, stopped = _Gone(), False
    try:
        for a, folders in targets:
            for folder, rel, size in folders:
                gone.take(a["id"], folder, rel, size)
    except KeyboardInterrupt:
        stopped = True
    if gone.folders:
        lines = [f"Deleted {gone.folders} folder{'' if gone.folders == 1 else 's'} for {len(gone.runs)} "
                 f"Run{'' if len(gone.runs) == 1 else 's'}, freeing {_amount(gone.freed)}."]
    else:
        lines = ["Nothing was deleted."]
    if gone.stayed:
        lines += ["Could not delete these folders:", *_listed(gone.stayed)]
    if stopped:
        return runs.EXIT_PAUSED, "\n".join(["", *lines, "It was stopped there. `sia tidy` deletes the rest."])
    if gone.stayed:
        return runs.EXIT_FAILED, "\n".join(lines)
    return runs.EXIT_OK, "\n".join(lines)


def _listed(lines: list[str]) -> list[str]:
    return [f"  {x}" for x in lines]


def command(k, days: int = DEFAULT_DAYS, yes: bool = False) -> tuple[int, str]:
    """`sia tidy [--days N] [--yes]`: see the module docstring. Returns (exit code, what to print)."""
    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        return runs.EXIT_REFUSED, "Not tidied: --days needs a whole number of days, 0 or more."
    print(f"Looking for copies kept by Runs that succeeded and ended more than {days} "
          f"day{'' if days == 1 else 's'} ago (adding up their files; this can take a minute)...", flush=True)
    targets, problems = _select(k, days)
    if not targets:
        if problems:
            return runs.EXIT_FAILED, "\n".join(["Could not look in these folders:", *_listed(problems)])
        return runs.EXIT_OK, "There is nothing to delete."
    targets = [(a, [(p, rel, _size(p)) for p, rel in folders]) for a, folders in targets]
    total = sum(size for _, folders in targets for _, _, size in folders)
    count = sum(len(folders) for _, folders in targets)
    one = len(targets) == 1
    lines = [f"{len(targets)} Run{'' if one else 's'} still {'has' if one else 'have'} copies: "
             f"{_amount(total)} in {count} folder{'' if count == 1 else 's'}."]
    by_size = sorted(((sum(size for _, _, size in folders), a["id"], [rel for _, rel, _ in folders]) for a, folders in targets),
                     key=lambda x: -x[0])
    lines += [f"  {run_id}  {_amount(size)}  {', '.join(rels)}" for size, run_id, rels in by_size[:MOST_NAMED]]
    if rest := by_size[MOST_NAMED:]:
        lines.append(f"  and {len(rest)} more, {_amount(sum(size for size, *_ in rest))}")
    print("\n".join(lines), flush=True)
    declined = False
    if yes:
        code, said = _delete(targets)
    elif not sys.stdin.isatty():
        code, said = runs.EXIT_REFUSED, "There is no terminal to ask in, so nothing was deleted. Run `sia tidy --yes` to delete them."
    else:
        try:
            answer = input("Delete them? [y/n] ")
        except EOFError:
            code, said = runs.EXIT_REFUSED, "Nobody answered, so nothing was deleted. Run `sia tidy --yes` to delete them."
        except KeyboardInterrupt:
            code, said, declined = runs.EXIT_PAUSED, "\nNothing was deleted.", True
        else:
            if answer.strip().lower() not in ("y", "yes"):
                code, said, declined = runs.EXIT_OK, "Nothing was deleted.", True
            else:
                code, said = _delete(targets)
    if problems:
        said += "\nCould not look in these folders:\n" + "\n".join(_listed(problems))
        if code == runs.EXIT_OK and not declined:
            code = runs.EXIT_FAILED
    return code, said
