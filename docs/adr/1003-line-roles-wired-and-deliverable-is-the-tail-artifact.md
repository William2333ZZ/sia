# A non-default Line takes its roles from its roles file and names its Deliverable

Status: accepted (#199, after ADR-1002).

The roles file of `product-delivery` was already written, but a Run did not use it: a node without `brief` gave the agent only the role name, and the entry refused to run the Line. Also, when a Line finished, its artifacts stayed in the history and nothing said which one was the Deliverable for the Requester.

## Decision

- `definition.load` reads the roles file with the same name into `Definition.roles`: `foo.json` goes with `foo.roles.json`. When a node has no `brief`, its prompt is built from the role's prompt, the data rule, the Station's general criteria, the Line's added criteria (ADR-1002) and the artifacts of upstream nodes. When a node has a `brief`, the definition-driven prompt uses that `brief` instead of the role prompt; the criteria and upstream artifacts are still added. A Line package (`sia/linepackage.py`) keeps the role prompt and puts the `brief` after it.
- `definition.check_roles_wired` is called when a Line package is loaded. A roles file that cannot be read or lacks a role needed by a node without a `brief` raises `DefinitionError` at the entry, instead of silently giving the agent only the role name. The default Line has no roles file; its prompts are the short kickoffs from `sia/kickoff.py`.
- A Line names its Deliverable node in the top-level `deliverable` field. The node must be an agent node that lists what it hands on in `produces` and must be a last node, meaning no other node needs it. A Line without that field appends no Deliverable. This replaced the earlier implicit rule that the artifact of the tail node was the Deliverable.
- The Deliverable is the text of that node's declared artifact, one Markdown document. When the Line finishes normally the text is appended after the end summary. When the Line declares a `wrapup`, the text is part of the wrapup instruction instead. Intermediate artifacts are not included. The program does not check the body format; requirements for it go in the Station's `criteria`.
- On a definition-driven Line, a review station that gives no verdict for `MAX_IDLE_TURNS` turns in a row is wrapped up as not passed. A reviewer that reports `give_up` is wrapped up as given up.
- Work that needs the Kernel (an Order choosing a Line, checking and delivering a Deliverable that is not a candidate version, Capacity, station environment) is listed in `docs/research/second-line.md`.
