"""Test fixture: the placeholder Workflow of Order #12 (the implementer does it once, the reviewer looks once, and it ends).

The Kernel skeleton tests (tests/test_kernel_skeleton.py) use it, so those tests look only at the Kernel's rules
and not at how the real Workflow (sia/workflow.py) arranges its steps. The Kernel copies this directory and runs it as the sia
package.

When the implementer is done it first asks the Kernel to prepare the review copy, then asks the reviewer to look with
code-review: the Kernel accepts it as done only
if "when the work copy changed, there is a review copy and then the reviewer passes it in the code-review round" (the floor of
Order #14). The reviewer's verdict comes from the fake agent's result
(tests/test_kernel_skeleton.Home.write_config gives it "pass" by default).

The Kernel runs it in the sandbox: it reads {"request", "history", ...} from standard input and writes one line to standard
output:
{"next": {"role", "prompt"}}, {"kernel": {"op": "review_copy"}} or {"done": {"ok", "summary"}}.
"""

import json
import sys

from sia import domain


def decide(request: str, history: list[dict]) -> dict:
    work = domain.brief(request)
    calls = [h for h in history if "kernel" not in h]
    if not calls:
        return {"next": {"role": "implementer", "prompt": work}}
    if len(calls) == 1 and len(history) == 1:
        return {"kernel": {"op": "review_copy"}}
    if len(calls) == 1:
        return {"next": {"role": "reviewer",
                         "prompt": "/mattpocock-skills:code-review " + work
                                   + "\n请检查 copy/ 里的改动，找出不该通过的理由。"}}
    return {"done": {"ok": all(h["ok"] for h in history),
                     "summary": "The implementer is done and the reviewer looked too (placeholder Workflow; Order #14 replaces it)."}}


if __name__ == "__main__":
    msg = json.load(sys.stdin)
    print(json.dumps(decide(msg["request"], msg["history"]), ensure_ascii=False))
