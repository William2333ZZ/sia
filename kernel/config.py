"""The Kernel config (protected Kernel): which file is in force, every read of it, and the one way to change it.

The decision maker writes `kernel/config.json`. While a dispatcher serves it keeps the last copy that read and
checked in `kernel/state/config-in-use.json` (kernel/parallel.py's InUse). A process that follows the last good copy
(the dispatcher and the workers it starts) reads that copy while the real one is broken, and the real one again as
soon as it checks. A command typed on the command line always reads the real one.

`k.config` is the config of one home:
- `file`: the file in force, decided afresh on every read;
- `raw()`: that file as a dict, {} when it does not read as a JSON object; section parsers take this;
- `for_runs`: the file that the Runs of a SIA at work go by, whoever asks; `trouble()`: why that is not the real one;
- `still(said)`: whether the real file, too, says what only the person may allow (a repository that everyone may read, the
  hosts that a project's programs reach);
- `checked()`: the limits and settings, ConfigError when they are wrong;
- `live(fallback)`: the same for a Run already going, which keeps `fallback` while the file is broken;
- `startable(k)`: everything a Run needs checked before it starts, and the models, program env, tools and
  network it runs with;
- `read_machine()`: the network and tools settings alone, for a command outside a Run;
- `rewrite()`: change the real file under its lock.

`Config(dir, change)` is the config as it would be after a change that is not written yet, so that a command can try it first:
every read gives what change(raw) makes of the file, while `rewrite()` still changes the file itself.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Callable

from kernel import agents, filelock, launcher, limits, seats, supply, survivors
from kernel.records import brief


class Unchanged(Exception):
    """Raised inside `Config.rewrite()` to leave the Kernel config as it was; the message says why, in plain words."""


def check(f: Path, change: Callable[[dict], dict] = dict) -> tuple[limits.KernelConfig, agents.Adapter]:
    """Read a Kernel config and check that it is written right, or would be after this change; raise ConfigError if not."""
    cfg = limits.load(f, change)
    team = agents.from_config(cfg.agent)
    seats.check(cfg, team)
    return cfg, team


def reads_keychain(kernel_dir: Path) -> bool:
    """Whether the instances of this home read the macOS keychain: while a Claude Code program is among its seats and
    the Kernel holds no login of its own for it (launcher.reads_keychain, #22). A home whose seats are other programs
    gives its instances none of it (the owner's decision of 2026-12-15): nothing there reads the keychain, and it
    holds the owner's GitHub login (ADR-0010). A config that does not read keeps the careful answer."""
    if not launcher.reads_keychain(kernel_dir):
        return False
    try:
        team = agents.from_config(limits.agent_of(Config(kernel_dir).raw()))
    except limits.ConfigError:
        return True
    return supply.needs_keychain(team.programs)


class Config:
    UNREAD = "The Kernel config cannot be read; dispatch stays on the old config"  # the alert and the head of `sia status` say the same
    NO_RUN = "SIA starts no Run now"  # they say this of a config that reads well (limits.NoRunMayStart)

    def __init__(self, kernel_dir: Path, change: Callable[[dict], dict] = dict) -> None:
        self.real, self.change = kernel_dir / "config.json", change
        # The config the dispatcher is using (the last one that passed the check). It stays here while dispatch runs
        # (InUse in kernel/parallel.py). follow_last_good: when the dispatcher and the processes it starts read the
        # config, they read this one (file) if the real one is broken right now.
        self.last_good = kernel_dir / "state" / "config-in-use.json"
        self.follow_last_good = False
        # Why the dispatcher's last reread failed, while it has not recovered. `sia status` is another process and reads it here (#802).
        self.unread = kernel_dir / "state" / "config-unread.json"
        self._real_verdict = (None, "")  # ((mtime_ns, size) of the real file, what trouble() says of it)
        self._live_seen = None  # (mtime_ns of the file in force, what live() returned for it)

    @property
    def file(self) -> Path:
        """Which config to read now, decided at each read: the last good one while the real one is broken, the real
        one again as soon as it is fixed. A single command-line command always reads the real one."""
        return self.for_runs if self.follow_last_good else self.real

    @property
    def for_runs(self) -> Path:
        return self.last_good if self.trouble() and self.last_good.is_file() else self.real

    def trouble(self) -> str:
        """What is wrong with the real file, in plain words, so that a running SIA goes by the last good one; "" for nothing."""
        try:
            st = self.real.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError as e:
            return f"the Kernel config {self.real} cannot be read ({e.strerror})"
        if self._real_verdict[0] != stamp:
            try:
                check(self.real)
                self._real_verdict = (stamp, "")
            except Exception as e:  # noqa: BLE001 -- whatever it says, it counts as broken
                self._real_verdict = (stamp, " ".join(limits.refusal_reason(e).split()) or type(e).__name__)
        return self._real_verdict[1]

    def raw(self, file: Path | None = None) -> dict:
        try:
            raw = json.loads((file or self.file).read_text())
        except (OSError, json.JSONDecodeError):
            return {}
        return self.change(raw) if isinstance(raw, dict) else {}

    def still(self, said):
        """For what the file in force says and only the person may allow, that everyone reads something or that a program reaches a
        host: what the real file says of it, as said(config) finds it. What they took back there is taken back, though something
        else in it is wrong and the last good one is in force. None: the real one does not read as a JSON object now, so nobody
        can tell."""
        try:
            real = json.loads(self.real.read_text())
        except (OSError, ValueError):
            return None
        return said(real) if isinstance(real, dict) else None

    def checked(self) -> limits.KernelConfig:
        return limits.load(self.file, self.change)

    def live(self, fallback: limits.KernelConfig) -> limits.KernelConfig:
        """The current Kernel config. If the decision maker changes the limits while SIA runs, a Run in progress uses
        the new ones at its next check (the ones from its start if they cannot be read)."""
        try:
            stamp = self.file.stat().st_mtime_ns
        except OSError:
            return fallback
        if self._live_seen and self._live_seen[0] == stamp:
            return self._live_seen[1]
        try:
            fresh = self.checked()
        except limits.ConfigError:
            fresh = fallback
        self._live_seen = (stamp, fresh)
        return fresh

    def startable(self, k) -> tuple[limits.KernelConfig, agents.Adapter]:
        cfg, team = check(self.file, self.change)
        if why := survivors.blind(k.home):
            raise limits.NoRunMayStart(why)
        if why := k.keychain_exposed:  # the owner's whole GitHub login in reach of a public repo (ADR-0036)
            raise limits.NoRunMayStart(why)
        agents.use_models(agents.checked_models(self.raw().get("models")))
        launcher.use_program_env(launcher.checked_program_env(self.raw().get("program_env")))
        launcher.use_tools(launcher.checked_tools(self.raw().get("tools")))  # before unready, which asks where they are
        if launcher.SYSTEM == "linux":
            launcher.require_sandbox()
            k.sandbox_read  # a wrong setting is reported before work starts
            if why := launcher.linux_problem(team.programs, self.raw().get("linux")):  # an opt-in for experimental
                raise limits.NoRunMayStart(why)
        for p in sorted(team.programs):  # each program's own set-up and stored login, as its adapter reads them
            if unready := team.adapters[p].unready(k):
                raise limits.NoRunMayStart(f"SIA did not start: {unready.why}. {unready.fix}")
        if any(not supply.program(p).fake for p in team.programs):  # reads 300 files, so it comes after what can last for days
            launcher.verify_plugin_copies()  # a changed skill copy is refused in plain words before work starts (PluginCopyChanged)
        launcher.use_network(self.network(required=any(not supply.program(p).fake for p in team.programs)))
        return cfg, team

    def network(self, required: bool) -> launcher.Network:
        """How this machine reaches the internet, as the config says (launcher.checked_network); ConfigError when
        it is wrong, or missing and required."""
        raw = self.raw()
        return launcher.checked_network(raw["network"] if "network" in raw else launcher.UNSAID, required)

    def read_machine(self, required: bool = False) -> str:
        """For a command outside a Run (the Claude login, onboarding a project, SIA's own commands, `sia doctor`): read
        the network and tools settings into the launcher, so gh, git and the login run as the config says. A wrong
        one leaves the Kernel's environment as it is (tools: found as if unnamed); a wrong or missing network is
        returned, in plain words, when required. startable says what is wrong before any Run."""
        try:
            launcher.use_tools(launcher.checked_tools(self.raw().get("tools")))
        except limits.ConfigError:
            launcher.use_tools({})
        try:
            launcher.use_network(self.network(required))
        except limits.ConfigError as e:
            launcher.use_network(launcher.Network(said=False))
            return str(e) if required else ""
        return ""

    def keep_last_good(self, text: str) -> None:
        self.last_good.parent.mkdir(parents=True, exist_ok=True)
        filelock.replace_text(self.last_good, text)

    def drop_last_good(self) -> None:
        self.last_good.unlink(missing_ok=True)

    def note_unread(self, head: str, reason: str) -> None:
        """head: UNREAD or NO_RUN."""
        self.unread.parent.mkdir(parents=True, exist_ok=True)
        filelock.replace_text(self.unread, json.dumps({"head": head, "reason": reason}, ensure_ascii=False))

    def note_read(self) -> None:
        self.unread.unlink(missing_ok=True)

    def why_unread(self) -> tuple[str, str]:
        """Why the dispatcher does not take in the real config now, as (UNREAD or NO_RUN, the reason). Both empty if it does, or
        if no dispatcher has recorded one."""
        try:
            data = json.loads(self.unread.read_text())
        except (OSError, ValueError):
            return "", ""
        why = str(data.get("reason") or "") if isinstance(data, dict) else ""
        return (str(data.get("head") or self.UNREAD), why) if why else ("", "")

    @contextlib.contextmanager
    def rewrite(self):
        """Change the Kernel config: the block gets it fresh under its lock and changes it in place; it is written
        back whole when the block ends and left untouched when the block raises. A config that does not read as a
        JSON object is never overwritten (Unchanged)."""
        with filelock.rewriting(self.real, self.whole, indent=2) as raw:
            yield raw

    def whole(self) -> dict:
        """What the person's file says now; Unchanged, with the reason, when it does not read as a JSON object."""
        try:
            raw = json.loads(self.real.read_text())
        except (OSError, ValueError) as e:
            raise Unchanged(f"The Kernel config cannot be read ({brief(str(e), 200)})") from None
        if not isinstance(raw, dict):
            raise Unchanged("The Kernel config is not a JSON object")
        return raw
