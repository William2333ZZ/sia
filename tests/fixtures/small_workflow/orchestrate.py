"""The Workflow's entry: the Kernel runs it in the sandbox (the protocol of Order #12, extended in #14).

It reads {"mode", "request", "item", "history"} from the Kernel on standard input and writes one line with the next
step to standard output: {"next": {...}}, {"kernel": {...}} or {"done": {...}}. sia/workflow.py decides how.
"""

import json
import sys

from sia import workflow

if __name__ == "__main__":
    print(json.dumps(workflow.decide(json.load(sys.stdin)), ensure_ascii=False))
