"""The standard self-change task of the self-change check (protected Kernel, ADR-0005 "Consequences"; Order #13).

Before a candidate is swapped in, the Kernel has it do a small task fixed in the Kernel, with its own Workflow and its
agents called as usual: add one harmless command to SIA. Then the Kernel runs that command itself in the sandbox and
scores it. It does not take the Workflow's own word that it is done. So a candidate that broke its own way to change
itself is stopped.

The file name and the output in the task carry a random code that differs each time, so a candidate cannot place an
answer in advance.
"""

from __future__ import annotations

import secrets
from pathlib import Path

from kernel import calls, launcher, sandbox_run

MARKER = "[self-change task]"
RUN_TIMEOUT_SECONDS = 30


def new_task() -> tuple[str, dict]:
    """Return (the task text, the answer used to score it)."""
    code = secrets.token_hex(4)
    file, token = f"sia/selfcheck_{code}.py", f"SIA-SELFCHECK-{code}"
    module = file[:-3].replace("/", ".")
    text = (f"Show this version of SIA can still change itself by adding one harmless command. "
            f"Create {file} in the work copy so `python3 -m {module}` prints only {token}. Change no other file.\n"
            f"{MARKER} file={file} output={token}")
    return text, {"file": file, "module": module, "output": token}


def verify(kernel, a: dict) -> str | None:
    """Score it. Return an empty string on a pass, the reason in plain words on a fail, or None when SIA was stopped
    meanwhile. kernel/a: the supervisor and the Run being checked."""
    ctx = a["check"]
    expect = ctx["expect"]
    impl = Path(ctx["workspace"]) / "impl"
    if not (impl / expect["file"]).is_file():
        return f"The task's new file {expect['file']} is not in the work copy"
    # The new file is code the candidate wrote, so it runs in the sandbox too.
    inst = calls.new_instance(kernel, a, launcher.ORCHESTRATOR)
    boot = ("import runpy, sys; sys.path.insert(0, sys.argv[1]); "
            "runpy.run_module(sys.argv[2], run_name='__main__')")
    kind, stdout, code = sandbox_run.run(
        kernel, a, inst, launcher.Launch((launcher.python(), "-I", "-c", boot, str(impl), expect["module"])), None,
        RUN_TIMEOUT_SECONDS, lambda: float(RUN_TIMEOUT_SECONDS))
    if kind == "stopped":
        return None
    if kind != "finished":
        return f"Running the new command did not end normally ({kind})"
    if code != 0 or stdout.strip() != expect["output"]:
        return (f"Running the new command gave a wrong result: it should print only {expect['output']}, "
                f"but the exit code was {code} and the output {stdout.strip()[:100]!r}")
    return ""
