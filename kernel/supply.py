"""The agent programs the Kernel can run, and the supplier each one belongs to (protected Kernel).

The one table of them: which supplier a program counts as, what a person calls it, whether its calls report dollars.
Everything else asks `program(name)`. Imports nothing from the Kernel: it is the lowest layer.
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Program:
    name: str          # as the Kernel config's agent names it
    family: str        # the supplier's own program: its instance state (sandbox rules, CODEX_HOME), plan and quota
    plain: str         # the program, as a person reads it
    family_plain: str  # the supplier's plan, as a person reads it
    dollars: bool      # its calls report dollars; the others report only time and tokens


_CLAUDE = Program("claude-code", "claude-code", "Claude Code", "Claude", True)
_CODEX = Program("codex", "codex", "Codex", "Codex", False)
_OPENCODE = Program("opencode", "opencode", "OpenCode", "OpenCode", False)
# The test programs (kernel/fake_agent.py) count as the supplier they imitate.
PROGRAMS = {p.name: p for p in (
    _CLAUDE, _CODEX, _OPENCODE,
    replace(_CLAUDE, name="fake", plain="假 Claude"),
    replace(_CODEX, name="fake-codex", plain="假 Codex"),
    replace(_OPENCODE, name="fake-opencode", plain="假 OpenCode"),
)}


def program(name: str) -> Program:
    """agents.from_config refuses a config naming any other program, so an unknown name here is a bug: it raises."""
    if name not in PROGRAMS:
        raise LookupError(f"{name!r} is no agent program the Kernel knows (kernel/supply.py PROGRAMS: "
                          f"{', '.join(PROGRAMS)})")
    return PROGRAMS[name]
