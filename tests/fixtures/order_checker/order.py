"""Test fixture: stands in for sia/order.py in the running version (the real one is written by SIA itself and is not in the
Kernel repo).

It follows only its command line contract: `python3 -m sia.order draft.json` exits 0 when it can be dispatched, 3 when it cannot
(listing each reason),
and 2 when it cannot be read. When the draft's own words hold CRASH it pretends "the command did not start" (exit 1). It takes
only a small part of the real criteria,
enough for the Kernel's tests to tell four cases apart: "good / not good / cannot be read / did not start".
"""

import json
import sys


def main(argv):
    if len(argv) != 1:
        return 2
    try:
        with open(argv[0], encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError) as e:
        print(f"Cannot read the Order file {argv[0]}: {e}", file=sys.stderr)
        return 2
    if isinstance(obj, dict) and "CRASH" in str(obj.get("raw_request")):
        raise RuntimeError("fixture: pretend the command did not start")
    reasons = []
    if not isinstance(obj, dict):
        reasons.append(("bad_format", "The Order must be a JSON object"))
        obj = {}
    if not str(obj.get("deliverable") or "").strip():
        reasons.append(("no_deliverable", "It does not say what to deliver"))
    if not [x for x in obj.get("acceptance") or [] if str(x).strip()]:
        reasons.append(("no_acceptance", "Acceptance is missing: it does not say what counts as done"))
    if not isinstance(obj.get("line"), dict) or not obj["line"].get("name"):
        reasons.append(("no_line", "No suitable Line: no Line was picked"))
    if not reasons:
        print("Can be dispatched.")
        return 0
        print("Cannot be dispatched yet:")
    for code, text in reasons:
        print(f"- [{code}] {text}")
    return 3


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
