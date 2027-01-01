# Wrapup and gate parameters are written in the Line definition

Status: accepted (#162, after #155).

A review verdict and a return were already driven by the definition (#155). Wrapup and gates were not. Who wraps up after a pass and what they may ask for was still hard-coded in `sia/workflow.py`, and a gate could only do an operation with no parameters. That blocked cases such as a verdict followed by a missing parameter, or one role that judges and then continues at an ordinary station (#65).

## Decision

- A Line definition may declare `wrapup`: `{node, role, requests, skills}`. It names the node whose pass starts the wrapup, who does the wrapup, and which of `skill`, `file_issue` and `suggest_label` may be requested. `role` defaults to the node's role; `requests` defaults to all three. `skills` lists the skills the wrapup may request. When the definition is read, the skill names are checked against the known skills. When `skills` is omitted only the reviewer's skills are allowed; `[]` allows no skill; a request for a skill outside the list is refused.
- A Line that declares `wrapup` cannot skip it. A builder's own `done`, a fail, an idle stop and a `give_up` all go through wrapup first. If the declared node has not passed when the builder reports `done`, the wrapup ends as a fail. The default Line declares the same fields, but it still runs its original wrapup code; it reads only the role, the allowed requests and the skills from them.
- On the default Line the wrapup is the turn after the pass. Before, the builder came first, only to write `done`. Nobody read what it wrote, and a passed change could be lost there. From the pass on the Order is not changed, a change note that stays out of its form is only named in the ending, a turn whose program breaks off counts as one that wrote nothing, and after `MAX_WRAPUP_TURNS` the wrapup ends with the verdict it came with. Only the reviewer takes its pass back, by a fail while it rewrites the note.
- A gate may declare `params`, each a `"node.artifact"` reference or a list of them. The value comes from an artifact that an upstream node declared. Reading the definition checks that the source is upstream and that the artifact is declared. `open_pr` is a gate operation whose parameters are `title` and `body`.
- When the Kernel refuses a gate that has parameters, work already passed upstream is kept. The refusal goes back to the role that asked for the gate, which may change the request and retry. When the number of failures is more than `MAX_RETURNS` (2), the Line ends as not passed.
- When a review station sends work back, the recorded `pass` verdicts of the other review stations in the returned range are cleared along with the rest of that range. The code clears them on every return, and tests with two review stations cover it.
- A gate that needs a person's yes needs Kernel support and is not part of this decision.
