"""The Kernel config (protected Kernel): which file is in force, every read of it, and the one way to change it.

The decision maker writes `kernel/config.json`. While a dispatcher serves it keeps the last copy that read and
checked in `kernel/state/config-in-use.json` (kernel/parallel.py's InUse). A process that follows the last good copy
(the dispatcher and the workers it starts) reads that copy while the real one is broken, and the real one again as
soon as it checks. A command typed on the command line always reads the real one.

`k.config` is the config of one home:
- `file`: the file in force, decided afresh on every read;
- `raw()`: that file as a dict, {} when it does not read as a JSON object; section parsers take this;
- `checked()`: the limits and settings, ConfigError when they are wrong;
- `live(fallback)`: the same for a Run already going, which keeps `fallback` while the file is broken;
- `startable(k)`: everything a Run needs checked before it starts, and the models, program env, tools and
  network it runs with;
- `read_machine()`: the network and tools settings alone, for a command outside a Run;
- `rewrite()`: change the real file under its lock.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from kernel import agents, filelock, launcher, limits, seats, supply, survivors
from kernel.records import brief


class Unchanged(Exception):
    """Raised inside `Config.rewrite()` to leave the Kernel config as it was; the message says why, in plain words."""


def check(f: Path) -> tuple[limits.KernelConfig, agents.Adapter]:
    """读一份内核配置、查它写得对不对；不对就抛 ConfigError。"""
    cfg = limits.load(f)
    team = agents.from_config(cfg.agent)
    seats.check(cfg, team)
    return cfg, team


class Config:
    UNREAD = "内核配置读不进来，派活停在旧配置上"  # 告警和 `sia status` 开头说的是同一句

    def __init__(self, kernel_dir: Path) -> None:
        self.real = kernel_dir / "config.json"
        # 派活进程正在用的那一份配置（最近一次查得过的），派活期间一直放在这里（kernel/parallel.py 的 InUse）。
        # follow_last_good：派活进程和它起的进程读配置时，真的那份这会儿是坏的就读这一份（file）。
        self.last_good = kernel_dir / "state" / "config-in-use.json"
        self.follow_last_good = False
        # 派活进程最近一次重读没读进来、还没恢复时，原因放在这里；`sia status` 是另一个进程，从这里读（#802）。
        self.unread = kernel_dir / "state" / "config-unread.json"
        self._real_verdict = (None, True)  # ((mtime_ns, size) of the real file, whether it checked)
        self._live_seen = None  # (mtime_ns of the file in force, what live() returned for it)

    @property
    def file(self) -> Path:
        """现在读哪一份配置：每次读都现判，坏了读最近一次好的，改好了马上又读真的。只是命令行的一条命令总读真的。"""
        if not self.follow_last_good or self._real_checks() or not self.last_good.is_file():
            return self.real
        return self.last_good

    def _real_checks(self) -> bool:
        try:
            st = self.real.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            return False
        if self._real_verdict[0] != stamp:
            try:
                check(self.real)
                self._real_verdict = (stamp, True)
            except Exception:  # noqa: BLE001 —— 写成什么样都只算坏的
                self._real_verdict = (stamp, False)
        return self._real_verdict[1]

    def raw(self) -> dict:
        try:
            raw = json.loads(self.file.read_text())
        except (OSError, json.JSONDecodeError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def checked(self) -> limits.KernelConfig:
        return limits.load(self.file)

    def live(self, fallback: limits.KernelConfig) -> limits.KernelConfig:
        """当前的内核配置：决定方运行中改了上限，正在做的 Run 下一次核对就按新的算（读不了就用开工时的）。"""
        try:
            stamp = self.file.stat().st_mtime_ns
        except OSError:
            return fallback
        if self._live_seen and self._live_seen[0] == stamp:
            return self._live_seen[1]
        try:
            fresh = limits.load(self.file)
        except limits.ConfigError:
            fresh = fallback
        self._live_seen = (stamp, fresh)
        return fresh

    def startable(self, k) -> tuple[limits.KernelConfig, agents.Adapter]:
        cfg, team = check(self.file)
        if why := survivors.blind(k.home):
            raise limits.ConfigError(why)
        if why := k.keychain_exposed:  # the owner's whole GitHub login in reach of a public repo (ADR-0036)
            raise limits.ConfigError(why)
        agents.use_models(agents.checked_models(self.raw().get("models")))
        launcher.use_program_env(launcher.checked_program_env(self.raw().get("program_env")))
        launcher.use_tools(launcher.checked_tools(self.raw().get("tools")))  # before unready, which asks where they are
        if launcher.SYSTEM == "linux":
            launcher.require_sandbox()
            k.sandbox_read  # 写得不对在开工前就说
            other = sorted(p for p in team.programs if not supply.program(p).linux)
            if other:
                raise limits.ConfigError("SIA 没有启动：在 Linux 上还不能用 "
                                         + "、".join(supply.program(p).plain for p in other) + " 这样的程序。")
        if any(not supply.program(p).fake for p in team.programs):
            launcher.verify_plugin_copies()  # 技能副本被改过就在开始前用大白话拒绝（PluginCopyChanged 是 ConfigError）
        for p in sorted(team.programs):  # each program's own set-up and stored login, as its adapter reads them
            if unready := team.adapters[p].unready(k):
                raise limits.ConfigError(f"SIA 没有启动：{unready.why}。{unready.fix}")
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

    def note_unread(self, reason: str) -> None:
        self.unread.parent.mkdir(parents=True, exist_ok=True)
        filelock.replace_text(self.unread, json.dumps({"reason": reason}, ensure_ascii=False))

    def note_read(self) -> None:
        self.unread.unlink(missing_ok=True)

    def why_unread(self) -> str:
        """派活进程现在读不进真的那份配置的原因；读得进、或者没有派活进程记过，是空的。"""
        try:
            data = json.loads(self.unread.read_text())
        except (OSError, ValueError):
            return ""
        return str(data.get("reason") or "") if isinstance(data, dict) else ""

    @contextlib.contextmanager
    def rewrite(self):
        """Change the Kernel config: the block gets it fresh under its lock and changes it in place; it is written
        back whole when the block ends and left untouched when the block raises. A config that does not read as a
        JSON object is never overwritten (Unchanged)."""
        def load() -> dict:
            try:
                raw = json.loads(self.real.read_text())
            except (OSError, ValueError) as e:
                raise Unchanged(f"内核配置读不出来（{brief(str(e), 200)}）") from None
            if not isinstance(raw, dict):
                raise Unchanged("内核配置不是一个 JSON 对象")
            return raw
        with filelock.rewriting(self.real, load, indent=2) as raw:
            yield raw
