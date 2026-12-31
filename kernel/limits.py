"""Resource limits and the Kernel config (protected Kernel, ADR-0007).

The Kernel config is kernel/config.json in the SIA home, filled in by the user. SIA's orchestration and its agents
cannot write here (the sandbox's write rules list the whole Kernel store as protected).

Two resource limits are required and have no default (spec #1, acceptance item 10):
- per_attempt_usd: the cost limit of one Run (US dollars, a backstop figure at public prices);
- per_attempt_minutes: the time limit of one Run (minutes; only time it really runs counts, not time stopped).

The total cost limit total_usd is gone (ADR-0021): normal work should not hit a limit, and unattended runs rely on
the dispatch gates (kernel/gates.py). An old config that has it is no error: it is ignored, with a note in `sia status`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

from kernel import supply

REQUIRED = {
    "per_attempt_usd": ("cost limit of one Run", "US dollars, for example 5"),
    "per_attempt_minutes": ("time limit of one Run", "minutes, for example 60"),
}
RETIRED = {"total_usd": "The total cost limit total_usd is gone (ADR-0021). The Kernel ignores it; you can delete it from the config."}

# The timeout of one agent call. It is not one of the three resource limits, so the Kernel gives it a default; the user
# can change it with call_timeout_seconds in the config. Each call's real timeout is also cut to the "time left".
DEFAULT_CALL_TIMEOUT_SECONDS = 30 * 60

# How long one of SIA's own commands (ADR-0015) may run at most. The user can change it with command_timeout_seconds in the config.
DEFAULT_COMMAND_TIMEOUT_SECONDS = 30


class ConfigError(Exception):
    """The config cannot be used; str() is a plain explanation for a person."""


class NoRunMayStart(ConfigError):
    """The config reads well, and still no Run may start now: what has to change is not in the file, or not only there."""


# How a refusal to start begins: written in Chinese for now, read in both languages (ADR-0038).
REFUSED, REFUSED_EN = "SIA 没有启动：", "SIA did not start: "


def refusal_reason(e: Exception) -> str:
    """The message of a refusal to start without its opening words."""
    return str(e).removeprefix(REFUSED).removeprefix(REFUSED_EN)


@dataclass(frozen=True)
class Limits:
    per_attempt_usd: Decimal
    per_attempt_seconds: Decimal


@dataclass(frozen=True)
class KernelConfig:
    limits: Limits
    agent: dict
    call_timeout_seconds: float
    sia_code_dir: Path | None
    # At most this many Runs at once (ADR-0016), 1 or more.
    parallel_attempts: int = 1
    # Limits by plan (#38, kernel/plan_usage.py): {program: PlanLimit}. Left out, the defaults apply, so there is always a limit.
    plan_limits: dict | None = None
    # The dispatch gate (ADR-0021): after this many failed Runs in a row, a program gets no new work.
    pause_after_failures: int = 5
    # Whether the Kernel merges a GitHub project's pull request once its checks pass (ADR-0025); false opens it and
    # stops. Left out, true, as before the key existed; `sia init` writes false.
    merge_projects: bool = True
    # Settings an old config still has that the Kernel no longer uses: {key: a note for a person}.
    retired: tuple = ()


def _positive(value) -> Decimal | None:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        d = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return d if d.is_finite() and d > 0 else None


def agent_of(raw: dict):
    """The Kernel config's agent settings, with the programs' own sections from the top level of the config
    (supply.SETTINGS: OpenCode's) for kernel/agents.py."""
    agent = raw.get("agent")
    sections = {s: raw[s] for s in supply.SETTINGS if s in raw}
    return {**agent, **sections} if isinstance(agent, dict) and sections else agent


def load(path: Path, change: Callable[[dict], dict] = dict) -> KernelConfig:
    """What this Kernel config says once change is made to it. ConfigError when it is written wrong."""
    try:
        raw = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, json.JSONDecodeError) as e:
        raise ConfigError(f"SIA did not start: the Kernel config {path} cannot be read ({e}).") from e
    raw = change(raw) if isinstance(raw, dict) else {}
    limits = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}

    values, missing = {}, []
    for key in REQUIRED:
        v = _positive(limits.get(key))
        if v is None:
            missing.append(key)
        values[key] = v
    if missing:
        lines = [f"SIA did not start: the resource limits are not all filled in. SIA does not set limits for you. In {path}, under \"limits\", fill in:"]
        for key in missing:
            plain, unit = REQUIRED[key]
            lines.append(f"  - {plain} ({key}): {unit}; it must be a number greater than 0.")
        raise ConfigError("\n".join(lines))

    # The agent adapter must be named too: there is no default to the real Claude Code (that would cost money).
    agent = agent_of(raw)
    timeout = _positive(raw.get("call_timeout_seconds"))
    code_dir = raw.get("sia_code_dir")
    parallel = raw.get("parallel_attempts", 1)
    if isinstance(parallel, bool) or not isinstance(parallel, int) or parallel < 1:
        raise ConfigError(f"SIA did not start: in the Kernel config {path}, parallel_attempts, how many Runs work at once, is {parallel!r}. "
                          "It must be a whole number of 1 or more.")
    streak = raw.get("pause_after_failures", 5)
    if isinstance(streak, bool) or not isinstance(streak, int) or streak < 1:
        raise ConfigError(f"SIA did not start: in the Kernel config {path}, pause_after_failures is {streak!r}. "
                          "It must be a whole number of 1 or more (after this many failed Runs in a row, a program gets no new work).")
    merge = raw.get("merge_projects", True)
    if not isinstance(merge, bool):
        raise ConfigError(f"SIA did not start: in the Kernel config {path}, merge_projects is {merge!r}. It must be true "
                          "(merge a project's pull request once its checks pass) or false (open it and stop).")
    return KernelConfig(
        limits=Limits(values["per_attempt_usd"], values["per_attempt_minutes"] * 60),
        agent=agent,
        call_timeout_seconds=float(timeout) if timeout else float(DEFAULT_CALL_TIMEOUT_SECONDS),
        sia_code_dir=Path(code_dir) if code_dir else None,
        parallel_attempts=parallel,
        plan_limits=_plan_limits(raw),
        pause_after_failures=streak,
        merge_projects=merge,
        retired=tuple(RETIRED[key] for key in RETIRED if key in limits),
    )


def _plan_limits(raw: dict) -> dict:
    from kernel import plan_usage  # plan_usage uses the ConfigError here
    return plan_usage.load_limits(raw)


def command_timeout_seconds(path: Path) -> float:
    """The timeout of SIA's own commands. Only this setting is read: SIA's commands do not need the limits filled
    in. If it cannot be read, or is not a number greater than 0, the default is used."""
    try:
        raw = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        raw = {}
    value = _positive(raw.get("command_timeout_seconds")) if isinstance(raw, dict) else None
    return float(value) if value else float(DEFAULT_COMMAND_TIMEOUT_SECONDS)
