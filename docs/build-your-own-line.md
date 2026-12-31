# Build a Line for your project

A Line is how an Order becomes a result: Stations in an order, with a review that can send work back. Without a
Line of its own, a project uses SIA's default one: implement, review, run the project's check command, merge.
This guide shows how to write a Line package, check it, install it and point a project at it.

The package format belongs to SIA's own part, so the version of SIA you run is the authority. The rules below
match the version a new home starts from; section 7 shows how to let that version judge your package.

## 1. When you need one

Write a Line when the default one is not enough: the work needs a step before building (a plan, a mapping
table), a review against that step, or check scripts that agents must not be able to edit. If the default Line
and a good check command do the job, skip this guide.

## 2. Package layout

```text
<pkg>/
  line/
    definition.json         required: the Stations, their order, where a failed review sends work
    definition.roles.json   the prompt for each role
    stations/*.json         the package's own Stations
    tools/*                 scripts that agents and the check command can run but not change
    console.json            names and colors for a console; the Kernel does not read it
```

`sia line install <pkg>` copies only `<pkg>/line/`. Each Run gets the installed copy as `../line/`, beside the
agents' working folders, so scripts are at `../line/tools/<file>`. When the project has a goal
(`sia project goal`), the Run also gets it as `../goal.md`, as it was when the Run started, and SIA
tells each Station so before the role's prompt. When an earlier Run failed at the same Order after your review Station
had judged its change, the new Run gets the change as that one left it, in `../last-try/change.patch`, and the last report on it
in `../last-try/review.md`. When a pull request that is open on GitHub has to do with the Order, the first Run gets its change in
`../pull-request/change.patch`, and what its author wrote in `../pull-request/text.md`. SIA says so at the end of the Order's text,
under a heading of its own.

The example below is a Line that ports one page at a time: plan, build, review against the plan.

## 3. definition.json

```json
{
  "name": "page-port",
  "purpose": "Port one page: list its features, build them, then review against the list.",
  "nodes": [
    {"id": "plan", "kind": "agent", "station": "page-plan", "role": "planner", "seat": "implementer",
     "produces": ["analysis"]},
    {"id": "build", "kind": "agent", "station": "page-build", "role": "builder", "seat": "implementer",
     "needs": ["plan"], "produces": ["work_product"]},
    {"id": "review-copy", "kind": "gate", "op": "review_copy", "role": "implementer", "needs": ["build"]},
    {"id": "review", "kind": "agent", "station": "page-review", "role": "reviewer", "seat": "reviewer",
     "needs": ["review-copy"], "reject_to": "build", "max_reworks": 2}
  ]
}
```

- `name`: lowercase letters, digits and hyphens, at most 40 characters. Projects and `sia line` use it.
- Top-level keys are `name`, `purpose`, `nodes`, and the rarely needed `after`, `wrapup` and `deliverable`. Any
  other key, a typo included, is refused.
- An `agent` node names its `station`, its `role` (the key into the roles file) and its `seat`, `implementer`
  or `reviewer`, which sets what the agent may write. `needs` lists the nodes before it; no cycles.
- `produces` names what the node hands on. The agent writes `.sia/result.json` as
  `{"artifacts": {"<name>": "<text>"}}`, and that text goes into later prompts, so hand on file paths, not
  files. A node without `produces` writes `{"done": "<one sentence>"}`.
- `deliverable` names the last node whose artifact is what the Line is for. The Run does not pass without it, and its text
  stands in the Run's result, cut at 500 characters. So write a longer document into a file of the project.
- `criteria` adds pass criteria to the Station's own; `brief` adds text after the role's prompt.
- A review node is one whose Station has `"reviews": true`. It must have `reject_to`, a node before it, and
  `max_reworks`, at least 1. Its agent writes `{"verdict": "pass" or "fail", "report": "<text>"}`, and a fail
  sends the report back to `reject_to`. It may not use the same Station as the work it reviews.
- A `gate` node has the Kernel act. `review_copy` must come before the review: the Kernel delivers only files that the
  reviewer passed. If the project's branch has moved since, it merges the newer work in, runs the check on the result
  and delivers that without a second review. `open_pr` takes `title` and `body`, each naming an artifact as `"<node>.<name>"`.
- Node ids may not be `work`, `fix`, `amend`, `submit-spec`, `submit-tickets`, `open-pr`, `wrapup-followup`,
  `wrapup-op`, or start with `wrapup-` or `skill-`.

## 4. definition.roles.json

```json
{"roles": [
  {"name": "planner", "prompt": "List each feature of the page in docs/plan/<page>.md. Hand back the path."},
  {"name": "builder", "prompt": "Build what the plan lists. Run bash ../line/tools/check.sh until it passes."},
  {"name": "reviewer", "prompt": "Check the code against the plan. Fail missing features and empty bodies."}
]}
```

Each role has a `name` and a `prompt`; `description` and `skills` are optional. Every node without a `brief`
must find its role here. Without this file an agent gets only the role's name.

SIA puts its own text before the role's prompt: how to work, the project, its check command, the `.github/` rule, the
tools, the data rule and the result format. So a prompt says only what its Station adds. How to work is pstack's guide:
a Station with a verdict reviews by its skill `interrogate`, and every other one works by `poteto-mode`. Where your
prompt says something else, your prompt holds. `{pstack}` in a prompt becomes the path of a pstack copy the agent can
read, so `Read {pstack}/skills/unslop/SKILL.md` opens another of its skills.

## 5. stations/*.json

One Station per file:

```json
{"name": "page-review", "purpose": "Review the build against the plan.",
 "criteria": ["Each line of the plan was checked"], "runner": "agent", "reviews": true,
 "agents": [{"role": "reviewer", "skills": []}], "inputs": ["work_product"], "outputs": ["work_product", "verdict"]}
```

- Required: `name`, `purpose`, `criteria`, `runner` (`agent` for your own), `agents` (exactly one for an agent
  Station), `inputs`, `outputs`. Optional: `reviews`, `environment`.
- Each input must be an output of a node right before it; the first Station takes only `request`. Pass on
  what later Stations need by listing it in `outputs` again.
- A package Station with the same name as a built-in one wins. Built in for agents: `implement`, `review`,
  `requirement-clarify`, `solution-design`, `delivery-summary` and `intake`. Built in for the Kernel: `check`
  and `install`, which a node cannot name; only `after` lists them.
- Every `*.json` in `stations/` is read; one unreadable file makes the whole package unusable.

## 6. tools/ and console.json

Every file in `tools/` is listed in each Station's prompt. Agents can run these scripts but not change them, so
the check an agent runs is the same check the Kernel runs. They run in the sandbox: on Linux with no network
but [the project's package hosts](operator-guide.md#packages-on-linux).

`console.json` is read only by a console, not by the Kernel: `{"line": "<name>", "stations": [{"id": "<node
id>", "label": "<name>", "color": "#rrggbb"}]}`.

## 7. Check a package

```bash
sia line install <pkg>
sia lines <name>
```

`sia line install` checks only the shape: a `line/` folder, plain files only, at most 5 MB, a valid `name`.
`sia lines <name>` reads the whole package by the rules that a Run follows. It shows the Line Station by Station,
or names the file and what is wrong in it.

Do this before a project uses the Line. Until then it does nothing, and later a broken one fails each Run that
starts on it. After a repair, install it again.

## 8. The check command

The review is a filter; the check command decides. The Kernel runs it in the sandbox after the review passes,
on the exact tree it will merge, and merges only on exit code 0. It is registered in the Kernel config, so
agents cannot change which command runs.

- Put the check's scripts in `tools/`, not in the project, where the implementer could edit them.
- Make an empty or half-done change fail. Compiling is not enough: an empty function compiles.
- Print the reason for a failure last: the Kernel hands the end of the output back to the implementer, at most
  twice, then the Run fails. On Linux it fails at once when the tests asked for a host that is closed and that
  they did not pass without before, because no agent can open one.
- Fail clearly when the environment is missing something. On Linux there is no network until you
  [let the project install packages](operator-guide.md#packages-on-linux). List read-only tool
  folders in `sandbox_read` in the Kernel config and pass their paths with `env`:
  `--check "env TOOLS=/opt/tools bash ../line/tools/check.sh"`.
- It times out after `checks_timeout_seconds`, 600 by default, and a timeout fails the Run.

## 9. Install and use it

```bash
sia project onboard <owner>/<repo or local folder> --check "bash ../line/tools/check.sh" --line <pkg> --dry-run
sia line install <pkg>
sia line list
sia project line <project> page-port
```

`onboard --line <pkg>` installs and assigns in one step. The Kernel keeps its own copy: edits to `<pkg>` take
effect only after another `sia line install`. A Run keeps the copy it started with. `sia line back <name>`
returns to the previous copy, and `sia project line <project>` with no Line returns the project to the default.

## 10. Write Orders for it

Agents see only the Order's locked text, not comments or chat. Say which page or feature, where it is in the
source, where read-only material is (an absolute path inside `sandbox_read`), what counts as done, and what is
out of scope. One Order per page or feature: an agent call stops after `call_timeout_seconds`, 1800 by default.
Approve Orders that touch the same files one at a time; parallel Runs on the same files meet merge conflicts.

## 11. When something goes wrong

Start with `sia status`, then the Run's last events in `$SIA_HOME/kernel/records/events.jsonl`.

- **Every Run fails at once after install.** A file in `stations/` does not parse. macOS `tar` adds `._*`
  files; pack with `COPYFILE_DISABLE=1 tar -czf line.tgz -C <pkg> line` and reinstall.
- **A Run times out in its first Station.** The Order is too big; split it before raising the timeout.
- **The check keeps sending work back.** Read the end of its output in the hand-back. If the environment is
  wrong, fix the config or the command; the implementer cannot.
- **The Run fails because the copy to push is not the one that passed Review.** Add the `review_copy` gate before
  the review.
- **Orders are approved but nothing starts.** `sia status` names the cause, such as a Line that is not installed.
