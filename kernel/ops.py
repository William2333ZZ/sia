"""The orchestrator-op registry (protected Kernel).

`OPS` is every op the Kernel performs for an orchestrator step, in one literal, plus the picking op that
kernel/picking.py adds when it is imported; `OF_LINE` holds a Line's own op for its Runs; `perform` runs one, with the
memo that keeps a step that is done again from repeating what it already did.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from kernel import decision, desks, order_ops, review_copy, runs, workflow_host
from kernel.limits import ConfigError
from kernel.records import brief


def perform(k, a: dict, op: dict, time_left=lambda: float("inf")) -> dict:
    """time_left: the Run's time left (kernel/step.py), handed to an op that runs for a while (Op.timed)."""
    name = op.get("op") if isinstance(op.get("op"), str) else repr(op.get("op"))[:50]
    entry = {"step": op.get("step") if isinstance(op.get("step"), str) else str(name), "kernel": name}
    spec = OF_LINE.get((a.get("kind"), name)) or OPS.get(name)
    handler = spec.handler if spec else None
    c = runs.ctx(a)
    sig = json.dumps(op, sort_keys=True, ensure_ascii=False, default=str)
    if c.get("op_memo", {}).get("op") != sig:  # a different op: what the earlier one did no longer matters
        c["op_memo"] = {"op": sig, "done": {}}
    c["op_memo"].setdefault("at", len(c["history"]))  # where it was first tried; a retry keeps it (workflow_host.key)
    try:
        if handler is None:
            raise workflow_host.OpError(f"The Kernel has no op named {name!r}")
        if a.get("phase") == "check" and not spec.in_check:
            raise workflow_host.OpError("During the self-change check you may only prepare the review copy: no GitHub, no decision maker")
        ok, data, output = handler(k, a, op, time_left) if spec.timed else handler(k, a, op)
        c["op_memo"].pop("at")  # carried out, if only to a "no": the same op sent again is a new request
    except decision.Waiting:
        # Waits for the decision maker: record this step and redo it as is on resume. The parts already done are in
        # op_memo and are not done twice. A step that failed is redone the same way (op_memo is cleared only on
        # success).
        c["pending_op"] = desks.tag(a, op)
        k.record.event("kernel_op_waiting", a["id"], op=name)
        raise
    except (workflow_host.OpError, KeyError, ConfigError) as e:
        ok, data, output = False, {}, f"The Kernel did not run this step: {e}"
    c.pop("pending_op", None)
    if ok:
        c.pop("op_memo", None)
    data = desks.tag(a, data)
    entry.update(ok=ok, data=data, output=output)
    k.record.event("kernel_op", a["id"], op=name, ok=ok, data=data, output=brief(output, 300))
    return entry


@dataclass(frozen=True)
class Op:
    handler: Callable[..., tuple[bool, dict, str]]  # (k, a, op) -> (ok, data, output)
    in_check: bool = False  # allowed during the anti-brick check: it touches neither GitHub nor the decision maker
    timed: bool = False  # the handler takes the Run's time left as a fourth argument, and stops at it


OPS = {
    "remote_check": Op(review_copy.op_remote_check),
    "review_copy": Op(review_copy.op_review_copy, in_check=True),
    "run_checks": Op(review_copy.op_run_checks),
    "submit_spec": Op(order_ops.op_submit_spec),
    "submit_tickets": Op(order_ops.op_submit_tickets),
    "amend": Op(order_ops.op_amend),
    "file_issue": Op(order_ops.op_file_issue),
    "suggest_label": Op(order_ops.op_suggest_label),
    "open_pr": Op(order_ops.op_open_pr),
}
# A Line's own op for its Runs, in place of the one in OPS: (the Run's kind, op name) -> Op. The Line's module adds
# it with for_line when it is imported, as kernel/picking.py adds its op to OPS (kernel/kernel_flow.py: the review copy).
OF_LINE: dict[tuple[str, str], Op] = {}


def for_line(kind: str, name: str, op: Op) -> None:
    """Put a Line's own op in OF_LINE. One per (kind, name): a second would silently replace the first."""
    if (kind, name) in OF_LINE:
        raise ValueError(f"{kind} {name} is already registered")
    OF_LINE[(kind, name)] = op
