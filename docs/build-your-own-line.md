# Build your own Line

This is for an agent that is building a Line for its own project on SIA. Read it and follow it. You should get as far as
"an Order goes through my Line, passes the check, and is merged into the project".

Every command, config entry and validation rule here was checked against the code. The few places that could not be checked
are marked "not checked".
In the examples, angle brackets are placeholders: `<repo>` is the SIA code folder, `<home>` is the SIA home, `<pkg>` is the
folder that holds the Line package.
Commands are written as `sia ...`. In practice that is `python3 <repo>/bin/sia --home <home> ...`.

Vocabulary: Agency, Line, Station, Workflow, Agent, Kernel, Order, Deliverable, Run, Capacity. For their meaning, see
[operator-guide.zh.md](operator-guide.zh.md).
The Kernel knows only two sandbox roles: the implementer `implementer` (can write the work copy) and the reviewer `reviewer`
(can write only the reviewer's folder).

## Contents

1. Do you need your own Line
2. What a Line package looks like
3. `definition.json`
4. `definition.roles.json`
5. `stations/*.json`
6. `tools/` and `console.json`
7. Which packages are refused
8. How to write a good prompt for a Station
9. The check command: the real quality gate
10. Register the project and the check command
11. Install and update the package
12. Write Orders
13. Run and watch
14. Config reference
15. Update a running deployment
16. Troubleshooting
17. Checklist

## 1. Do you need your own Line

Without a Line package, a project's Runs use the default Line: the implementer implements -> the reviewer reviews -> the
Kernel runs the project's registered check command -> merge.
For an ordinary "change code, run tests" project the default Line is enough. Just register the project and its check
command (section 10). You do not need a package.

Write your own Line package only in these cases:

- You need Stations before implementation (analyse first, write a mapping table first, settle a plan first), and the later
  Stations must get their output;
- Each Station needs its own prompt and pass criteria, not the generic "implement" and "review";
- The review must compare against material the Line itself defines (a mapping table, a checklist);
- You want your own scripts, shared by the agents and the check command.

What a Line package can set: the Stations, their order, which Station work is sent back to and how many times, prompts,
pass criteria, scripts, and the Station names and colours on the console.
What a Line package cannot set: time and token limits, what the sandbox can see, whether there is network, which command is
the check command, which project uses which Line. These are in the Kernel config. If a package writes them, the Kernel
ignores them.

One home can have several Lines installed. Each project says in its own registration which Line it uses
(`sia project line <project name> <Line>`, or `--line` when you onboard the project, section 10). `"line": "<name>"` in the
config is the default: Runs of projects that name no Line of their own use it. If neither is written, they use the default
Line. Runs where SIA changes itself are not affected.

## 2. What a Line package looks like

```text
<pkg>/
  line/
    definition.json         Required. Stations, order, send-back
    definition.roles.json   Role prompts (fixed file name: the definition's file name without .json, plus .roles.json)
    stations/*.json         This Line's own Stations
    tools/*                 Scripts. Agents and the check command can read them but not change them
    console.json            Station names and colours on the console (only the console reads it)
```

`sia line install <pkg>` copies only the one folder `<pkg>/line/`. You can put anything outside `line/` (tests, deploy
scripts, notes). The Kernel does not look at it.

When each Run starts, the Kernel puts the copy installed at that moment into the workspace's `line/`. An agent's working
folder is the workspace's `impl/` (implementer) or `review/` (reviewer),
so for agents and the check command, the package's scripts are all under `../line/tools/`.

One small example runs through this whole guide ("one page at a time"). It loads. The real example is the Android to
HarmonyOS Line:
analyse (write a mapping table) -> port (write code and run the check itself) -> review copy gate -> review (compare the
source with the mapping table line by line).

## 3. `definition.json`

```json
{
  "name": "page-port",
  "purpose": "One page at a time: write a checklist first, implement from it, then review against it.",
  "nodes": [
    {"id": "plan", "kind": "agent", "station": "page-plan", "role": "Plan", "seat": "implementer",
     "produces": ["analysis"]},
    {"id": "build", "kind": "agent", "station": "page-build", "role": "Build", "seat": "implementer",
     "needs": ["plan"], "produces": ["work_product"],
     "criteria": ["Every item marked \"do\" in the checklist has code"]},
    {"id": "review-copy", "kind": "gate", "op": "review_copy", "role": "implementer", "needs": ["build"]},
    {"id": "review", "kind": "agent", "station": "page-review", "role": "Review", "seat": "reviewer",
     "needs": ["review-copy"], "reject_to": "build", "max_reworks": 2}
  ]
}
```

### Top-level keys

Only these keys are accepted. One extra key is refused (a typo such as `afterr` is refused too):

- `name` (string): the Line's name. Lowercase letters, digits and hyphens only, starting with a letter or digit, at most
  40 characters. `sia line install` and `"line"` in the config both go by it.
- `purpose` (string, optional): one sentence on what this Line does.
- `nodes` (non-empty list): one node per Station, see below.
- `after` (list of strings, optional): names of Stations the Kernel runs after the nodes are done (their `runner` must be
  `kernel`). In a project Run, the Kernel already runs the check and the merge with the project's registered command, so
  the real package does not use it. What it does in a project Run is not checked. Better leave it out.
- `wrapup` (object, optional): the wrap-up: `{"node": node id, "role": role, "requests": [...], "skills": [...]}`.
  `requests` can only be `skill`, `file_issue`, `suggest_label`.
- `deliverable` (string, optional): names a last node that declares `produces`. The full text of its output is attached
  after the closing summary. Only for Lines whose Deliverable is a document.
- `说明` (any, optional): a note for people. The key is the Chinese word for "note"; the loader accepts only this spelling.

### Node fields

`kind` is `agent` (a Station an agent works) or `gate` (a gate that has the Kernel do one operation).

An `agent` node accepts only these fields:

- `id`: required, unique. Starts with a lowercase letter or digit, may contain hyphens, at most 40 characters. It cannot be
  `work`, `fix`, `amend`, `submit-spec`, `submit-tickets`, `open-pr`, `wrapup-followup`, `wrapup-op`, and cannot start with
  `wrapup-` or `skill-`. In the Kernel's records and on the console, the Station is called by this `id`.
- `station`: which Station it uses. The package's `stations/` is searched first, then SIA's own Stations; on a name clash
  the package's wins. A Station that does not exist, or whose `runner` is `kernel`, is refused.
- `role`: the role name, used to take the prompt from `definition.roles.json`. If missing, the role of the agent in the
  Station is used. A node with neither `station` nor `role` is refused.
- `seat`: the sandbox role, only `implementer` or `reviewer`. If missing it is inferred: if `role` is itself one of the two,
  that one; otherwise a node that uses a review Station is `reviewer` and the rest are `implementer`. Better write it
  always.
- `needs`: which nodes it comes after: a list of node `id`s. If missing, it is the first Station. They must exist and must
  not form a cycle.
- `produces`: the names of the outputs this Station hands over (you choose the names, no duplicates). When the agent is
  done it must write `{"artifacts": {"name": "content"}}` to `.sia/result.json`, all of them, or it is not done. The content
  goes as is into the prompts of the Stations downstream. So have the agent hand over file paths only, never whole texts.
  For a Station without `produces`, the agent writes `{"done": "one sentence"}` to say it is done.
- `criteria`: pass criteria this Line adds at this Station (a non-empty list of strings). Only on a node that uses a
  `station`. The prompt lists the Station's own criteria first, then these.
- `brief`: an extra piece of text (a string). If written, it follows the role prompt. When the package has a roles file, a
  node without `brief` must find its role in it.
- `reject_to`: which Station a failed review sends work back to. It must be a strict upstream node (reachable backwards
  along `needs`), and not the node itself.
- `max_reworks`: at most how many times work is sent back, an integer of at least 1. Beyond that, the Run ends as failed.

A `gate` node accepts only `id`, `kind`, `role`, `needs`, `op`, `params`. There are only two `op`s:

- `review_copy`: no parameters. The Kernel makes the work copy's current content into a review copy and gives it to the
  reviewer. **A review Station must have it before it.**
  Loading does not check this. But before the merge, the Kernel checks that the copy to be merged is the last review copy
  the reviewer got. If not, it refuses to deliver.
- `open_pr`: the parameters are exactly `title` and `body`, each written as `"node id.output name"` (or a list of these).
  The source must be an output declared by a node upstream of the gate.

### About review Stations

A review Station is an `agent` node that uses a review Station (`"reviews": true` in the Station). What counts is the
Station's `reviews`, not the node's name.

- Every review Station in the package **must** have `reject_to` and `max_reworks`. If one is missing, the whole package is
  refused at the entry.
- Only review Stations can have these two. On any other node they are refused.
- The Station that reviews and the Station that does the work cannot be the same Station (neither its upstream Station nor
  its `reject_to` target can use the same Station as it does).
- The review Station's agent writes `{"verdict": "pass" or "fail", "report": "the full verdict"}` to `.sia/result.json`.
  On `fail`, `report` goes back word for word to the `reject_to` Station, and that Station and those downstream of it work
  again.
- SIA starts the review Station's prompt with `/mattpocock-skills:code-review`. The Kernel accepts only a verdict written in
  such a review round. This is automatic and needs nothing from you, but do not teach the reviewer in the prompt to hand in
  the verdict any other way.

### Inputs and outputs must match

Each Station declares `inputs` and `outputs` (output "kinds"). Loading checks that every `input` of a Station appears in the
`outputs` of the Stations right upstream of it.
Gates pass straight through. The first Station can only take `request`. In the example: `page-plan` takes `request` and
hands out `analysis`, `page-build` takes `analysis` and hands out `work_product`, `page-review` takes `work_product`.

## 4. `definition.roles.json`

```json
{
  "roles": [
    {"name": "Plan", "prompt": "For the page the locked Order names, write the checklist docs/plan/<page>.md: one line per feature, with where it comes from and which file it lands in. List what you are unsure of separately; do not guess. Hand over the file path only."},
    {"name": "Build", "prompt": "Implement from the checklist. When done, run bash ../line/tools/check.sh yourself until it passes; never change the check script to pass. If the body ends with a paragraph that starts with the Kernel note mark (内核说明), resolve it first."},
    {"name": "Review", "prompt": "Compare the code with the checklist item by item. Missing features, empty implementations and hard-coded fake data all fail. Write a check you did not run as \"not verified\"."}
  ]
}
```

| Field | Rule |
|---|---|
| `roles` | Non-empty list |
| `name` | Required, unique. A node's `role` is looked up by it |
| `prompt` | Required, non-empty. The whole text for this role |
| `description` | Optional string, for people |
| `skills` | Optional list of strings. One skill cannot be in two roles. See the note below |
| `artifacts` | Optional list of strings. No code reads it |

On `skills`: when a Run goes by a Line package, the "skills you can request" listed in the prompt come from the lists of
SIA's own two roles, and the Kernel allows only what its fixed table of who does what allows. Writing skills here adds
none.

One extra field is refused. If the roles file exists and a node without `brief` finds no role in it, the package is refused
at the entry. Without a roles file there is no error, but the agent gets only a role name. So always ship this file.

The Kernel note mark in the Build prompt starts the note the Kernel writes when it sends work back (section 8). It is the
bracketed Chinese word `内核说明` ("Kernel note") until the prompts move to English, so the prompt names it as written.

## 5. `stations/*.json`

One file per Station:

```json
{
  "name": "page-review",
  "purpose": "Review the implementation against the checklist item by item.",
  "criteria": ["Every item in the checklist was checked", "A fail says which line and why"],
  "runner": "agent",
  "reviews": true,
  "agents": [{"role": "Review", "skills": []}],
  "inputs": ["work_product"],
  "outputs": ["work_product", "verdict"]
}
```

- `name`: required, unique in the library. On a name clash with one of SIA's own Stations, the package's is used.
- `purpose`: required, non-empty.
- `criteria`: required, a non-empty list of strings. This Station's general pass criteria; they go into the prompt.
- `runner`: `agent` or `kernel`. A package's own Stations are almost always `agent`.
- `reviews`: boolean, optional, default `false`. `true` makes it a review Station: the node must have `reject_to` /
  `max_reworks`, and its role defaults to `reviewer`.
- `agents`: with `runner` `agent`, exactly one `{"role": "role name", "skills": [...]}`; with `kernel`, it must be empty.
  `skills` works as described in the previous section.
- `inputs` / `outputs`: required, non-empty lists of strings. Anything to pass on as is must be written again in `outputs`
  (a review Station also lists `work_product` in `outputs`).
- `environment`: optional, `{"reads": [...], "writes": [...], "tools": [...]}`. It only declares; nothing enforces it.

SIA's own Stations that you can use directly: `implement` (takes `request`, hands out `work_product`), `review` (a review
Station; takes `work_product`),
`requirement-clarify`, `solution-design`, `delivery-summary`, `intake`, and `check` and `install`, which the Kernel does.

Every `*.json` under `stations/` is read. If any one cannot be read, the whole package cannot be used (see the `._*` files
in section 16).

## 6. `tools/` and `console.json`

**`tools/`**: put scripts here. The relative path of every file in it is listed in every Station's prompt
("`../line/tools/<file>`"). Agents can run them but cannot change them.
The check command also calls scripts from here, so "the check the agent runs itself" and "the check the Kernel runs at the
end" are the same one. The scripts run only in the sandbox: on Linux there is no network, and `/tmp` is empty.

**`console.json`**: only for the read-only console. The Kernel does not read it.

```json
{
  "line": "page-port",
  "stations": [
    {"id": "plan", "label": "Plan", "color": "#4fc3f7"},
    {"id": "build", "label": "Build", "color": "#ffb74d"},
    {"id": "review", "label": "Review", "color": "#ba68c8"},
    {"id": "device", "label": "Device", "color": "#e57373", "state": "blocked", "why": "no device"}
  ]
}
```

| Field | Meaning |
|---|---|
| `line` | The Line's name |
| `stations` | A list of objects. If it is not a list, the console ignores the whole file and says so in a warning |
| `id` | Required. It must match a node `id` in `definition.json`; only then does that part of the timeline get a name and colour. Gates need no entry |
| `label` | The name shown; without it, the `id` |
| `color` | `#rgb` or `#rrggbb`; anything else counts as missing and is drawn grey |
| `state` / `why` | With `state` `blocked` the Station is a greyed dashed box showing `why`: it does not exist yet (say, it waits for a device) |

## 7. Which packages are refused

There are two points in time, and they check different things.

**At `sia line install`** (only these; it does not check whether the definition is right):

- `<pkg>` has no `line/` folder, or it is a symbolic link;
- `line/` contains a symbolic link or another file that is not a regular file;
- `line/` is larger than 5 MB in all;
- `line/definition.json` has no readable `name`, or `name` is not lowercase letters, digits and hyphens.

**At the start of every Run, when SIA reads the package** (if one of these fails, that Run fails; it does not fall back to
the default Line):

- `definition.json` cannot be read or is not valid JSON; `name` does not match the Line name in the config;
- an unknown top-level key; `nodes` is empty; a node has an unknown field; an unknown `kind` or `op`;
- a node `id` is repeated, badly formed, or a reserved name;
- `needs` points to a node that does not exist, or forms a cycle;
- a Station it uses does not exist, or is a Station the Kernel does; inputs and outputs do not match;
- `stations/` has a file that cannot be read or is not valid (missing fields, extra fields, wrong types, duplicate names);
- a review Station has no `reject_to` / `max_reworks`; a non-review Station has them; `reject_to` is not upstream; the
  Station that reviews is the Station that does the work;
- `seat` is not one of the two roles;
- a node without `brief` finds no role in the roles file, or the roles file itself is not valid;
- the `role` of `wrapup` is neither a sandbox role nor the role of any node.

So **read the package yourself before you install it**. `sia lines check` uses SIA's own Station library. It does not know
the package's `stations/`, and it cannot find "a review Station without `reject_to`". Do not rely on it.
The reliable way is to call the loading code directly (the same code as at run time). Take the `sia/` folder of the SIA
version you will use, and run this in the folder above it:

```bash
python3 -B -c '
import json, sys
from sia import linepackage
d = sys.argv[1]
name = json.load(open(d + "/definition.json", encoding="utf-8"))["name"]
p = linepackage.load({"project": {}, "line": {"name": name, "dir": d}})
print("usable:", [(n.id, n.seat or "gate") for n in p.defn.nodes], p.tools)
' <absolute path of pkg>/line
```

If it passes, it prints every Station and its role. If not, it raises `DefinitionError`, and the last line says which
Station and what the problem is. Put this in the package's own tests.

## 8. How to write a good prompt for a Station

The prompt a Station's agent really gets is, in order: the project description and general rules (added by SIA) -> the list
of scripts under `../line/tools/` -> `Your role: <role>` plus the role's `prompt` from the roles file ->
the node's `brief` -> the pass criteria (the Station's `criteria` plus the node's `criteria`) -> the Order's body -> the
outputs of the upstream Stations -> the review verdict, word for word, when work was sent back -> how to hand in the result.

When you write it:

- **One Station does one thing. Say which file it hands over and where it goes.** In the example the plan Station writes
  only `docs/plan/<page>.md`. The Stations downstream read that fixed path. They do not rely on what the upstream Station
  "said".
- **Outputs are paths only.** The content of `artifacts` goes whole into the downstream prompts. A single prompt over 120000
  bytes cannot start.
- **Set a format a machine can check.** The HarmonyOS Line fixes the mapping table's header to four columns. The "this time"
  column can only say do / don't, and the "lands in" column says `relative/path#symbol`. Only then can the check script
  check it.
- **Make the "don'ts" concrete.** "No TODO left", "no empty click handler", "no hard-coded fake data in its place" are more
  useful than "ensure quality", and a script can check the first two.
- **Have the implementer run the check command itself first.** Write the command as it is
  (`bash ../line/tools/check.sh`), and say it must never change what the check uses in order to pass.
- **Tell it how to read the Kernel's words.** When the check fails or a merge conflicts, the Kernel writes the reason in the
  note it hands back. The note starts with the Kernel note mark, the bracketed word `内核说明`. Put a sentence in the role
  prompt: "If the body ends with a paragraph that starts with the Kernel note mark (内核说明), resolve it first".
- **Tell the review Station to "look for reasons it should not pass"**, and list item by item what counts as a fail. Have it
  write "not verified" honestly; it must never write a check it did not run as passed.
- **Do not put environment details other than paths, keys or addresses in the prompt.** The paths it needs come from the
  Order's body, or from the check command's environment variables.
- Do not rely on the prompt alone for what a prompt cannot hold: what can be written as a check, write as a check (next
  section).

## 9. The check command: the real quality gate

Review is only a sieve: the same model reviewing itself misses the same things. **Whether a change can be merged is decided
by the one check command the Kernel runs in the sandbox, and only by its exit code.**

- When: after the reviewer passes the change, before the merge. It checks the tree that will really be merged (if the
  target branch moved, the tree after the merge).
- Where it runs: in a copy of its own, as the implementer, with the project root as the working folder; the package is
  under `../line/`. On Linux there is no network.
- Time limit: 600 seconds by default; `checks_timeout_seconds` in the Kernel config changes it. A timeout counts as a fail,
  and the work is not sent back to the implementer: the Run fails directly.
- On a fail: the Kernel hands the reason and the end of the output back to the implementer to fix. After the fix it is
  reviewed and checked again. Work is sent back at most 2 times; if it still fails, the Run fails.
- The command is registered in the Kernel config, and only the decision maker can change it. Agents cannot change "which
  command runs". But if the scripts the command calls are in the project repository, agents can change them. So **put the
  check scripts in the Line package's `tools/`** (read-only in the workspace).

### What the check must check

Running only the build or the tests is not enough: an empty implementation builds too. The check must keep both "did
nothing" and "did half" from passing.

The HarmonyOS Line's `tools/check.sh` has two steps. First it runs `tools/check_table.py` on the mapping table. Then it
copies the project to a temporary folder and really builds it; it passes only if the built package is found.
The idea of `check_table.py` is worth copying. This is how it keeps empty work from passing:

- no mapping table at all under `docs/port/` -> fail; a table with no rows -> fail;
- the header is not the four required columns, the separator row is wrong, a row is not four columns, "where from" or "how"
  is empty -> fail;
- "this time" is not do / don't -> fail;
- for every "do" row, "lands in" must be `relative/path#symbol`: the path must be inside the project, the file must really
  exist, and the symbol must really appear in the file (matched as a whole identifier) -> otherwise fail;
- a file that "lands in" points to contains `TODO` or `FIXME`, or has an empty click handler -> fail.

That is: for every item the agent promised in the table, the machine found the matching thing in the code. A promise
without code, or code that is an empty shell, cannot pass.
What it cannot check (behaviour that differs from the original, a whole feature left out of the table) is left to the review
Station. Name these in its prompt.

When you write your own check:

- Only exit code 0 is a pass. Print the reason for a fail to standard error. The last lines must make sense to both people
  and agents (the Kernel hands the end of the output back to the implementer).
- Do not write files into the project folder. To build, copy to a temporary folder.
- No network. Put dependencies in a read-only folder beforehand, let the sandbox see it with `sandbox_read` in the Kernel
  config, and pass the path to the script with an environment variable.
- If the environment is missing something (an environment variable not given, tools not all there), fail clearly and say
  what is missing. Never treat it as a pass.
- Use only what is surely on the machine (`bash`, the `python3` standard library).

## 10. Register the project and the check command

### Connect with one command (recommended)

```bash
sia project onboard <owner>/<repo> --check "<check command>" [--line <pkg or Line name>] [--queue own] [--seats <N>] --dry-run
```

First run it with `--dry-run` to see what it would do and how to undo each step. Then run it without `--dry-run`. In order,
it:

1. checks that the project's repository can be reached, is private, and has the target branch (or is empty). If anything is
   wrong it refuses and changes nothing (exit code 2);
2. with the local queue, accepts a local git folder in place of `<owner>/<repo>`: it registers it as `local/<folder name>`,
   and if the Kernel's local repository has no target branch yet, pushes the folder's HEAD into it;
3. with `--line` given a folder, installs that package (as `sia line install` does); given a name, uses the installed Line of
   that name. Either way it is written into this project's own registration;
4. registers the project (as `sia project add` below does); with `--queue own`, files its Orders in the project's own
   repository (as `sia project queue` does); with `--seats N`, takes N seats from the end of the shared pool for this project
   only (at least one stays for SIA; `--seats 0` gives them back). All of this is written into the Kernel config at once,
   and the whole config is checked again before it is written;
5. when Orders are filed in SIA's GitHub queue, makes the label `project:<project name>` in SIA's repository, so you can pick
   it when you file an Order on the web page;
6. says how to file the first Order and what to write in its body (section 12).

- Running the same command again changes nothing, and it says nothing was changed. If it fails partway (exit code 1), what
  was done stays; run it again to continue.
- The project name comes from the repository name by default (lowercase, other characters become hyphens). For another name
  use `--name`. A project already registered is found by its repository. Options you leave out keep their value, so
  `--check` is required only the first time.
- What SIA cannot undo is written out first: the label in SIA's repository, and the starting point pushed into the local
  repository. There is also no command to remove a registration yet (no `sia project offboard`); a person has to delete it
  from `projects` in the config by hand.
- It does not check whether the Line package is right (that happens when a Run starts). Check it first the way section 7
  says.

### Register by hand

```bash
sia project add <project name> <owner>/<repo> --branch main --check "<check command>"
```

- `<project name>`: lowercase letters, digits, hyphens, at most 40 characters; it cannot be `sia`.
- `<owner>/<repo>`: the repository on GitHub. With the local queue it must still have this shape (for example
  `local/my-app`); it is only a name.
- `--branch`: the target branch for delivery, `main` by default. It cannot start with `sia/`.
- `--check`: required. It is split into a list of arguments by shell rules and stored in the config, but **at run time it
  does not go through a shell**: no `&&`, pipes, redirects or `$variables`. To pass environment variables, use `env`:

```bash
sia project add my-app local/my-app --branch main \
  --check "env MY_TOOLS=<absolute path of the tools folder> bash ../line/tools/check.sh"
```

At most 20 arguments, each at most 500 characters. One branch of one repository can be registered under one name only.
Running `project add` again changes the registration.

The registration is written into `projects` in the Kernel config:

```json
{"projects": {"my-app": {"repo": "local/my-app", "branch": "main",
  "check": ["env", "MY_TOOLS=<absolute path of the tools folder>", "bash", "../line/tools/check.sh"]}}}
```

**Where the project's repository is with the local queue**: the Kernel makes a bare repository for each project in its own
store. `sia project list` prints the local path of that repository.
Push the project's starting content into it (`git push <that path> HEAD:refs/heads/main`), and fetch the finished work from
there too (`git fetch <that path> main`).
An empty repository works too: when the first Order is done, the Kernel creates the target branch.

Changes the Kernel does not accept (it sends them back or refuses them): changes to `.github/`, symbolic links whose target
contains `..` or starts with `/`, submodules.

## 11. Install and update the package

```bash
sia line install <pkg>      # <pkg> must contain line/
sia line list               # what is installed, which copy is in use, fingerprints
sia line back <name>        # go back to the previous copy
```

Then say which projects use it. `sia project line <project name> <name in definition.json>` writes it into that project's
registration, and only that project uses it. Or write `"line": "<name>"` in the Kernel config as the default for projects
that name no Line of their own. `sia project line <project name>` (with no Line) goes back to the default.
If a name is written but not installed: in a project's registration, only that project's Orders are not dispatched; as the
default, the Orders of every project that names no Line of its own are not dispatched. `sia status` says so.
`sia project line` does not accept a name that is not installed.

- The Kernel copies `line/` into its own store, numbers it, and records its fingerprint. Changing files in `<pkg>` after
  that **has no effect**. Run `sia line install` again.
- If you install the same content again, the Kernel says it is the same copy and did not reinstall it.
- A Run in progress uses the copy it started with. A new install affects only Runs that start afterwards. Changing which Line
  a project uses works the same way: Runs in progress do not change.
- When several projects use the same Line, a new install applies to all of them: `sia line list` says which projects' work
  uses it.
- When you move a package from one machine to another, mind the `._*` files in section 16.

The order of an update: change the package -> read it locally the way section 7 says -> copy it over -> `sia line install`
-> check the fingerprint with `sia line list` -> try a small Order.

## 12. Write Orders

An Order is a title and a body. The implementer and the reviewer **see only the body locked at approval**. They do not see
comments, or anything you said to anyone else.

- GitHub queue: open an issue in the repository, add the label `project:<project name>`, then `sia approve <number>`.
- Local queue:

```bash
sia order add --project <project name> --title "<title>" --body-file <body.md>
sia order list
sia approve <number>
```

An Order filed with `order add` is not approved. Approval locks the title and the body. Changing the body after that does
not affect what was locked.

### What to write in the body

SIA's own Order drafts have a fixed format (`docs/order-format.md` on the `sia-live` branch). An Order for a project's Line
has a body in free Markdown, but write all of these:

- **Which one to do**: which page, which feature. When you say "this page", give its place in the source.
- **Where the material is**: the absolute path of read-only reference material (the path must be in `sandbox_read`, or the
  sandbox cannot see it), and the fixed version (the commit).
- **Acceptance conditions**: results you can observe, one by one. The reviewer checks against them.
- **What not to do**.
- When you refer to another Order, copy its content in; do not write only its number. Agents cannot read that Order.

### What size is right

**One Order does one page or one feature.**

- An Order that is too big times out at the first Station. A single agent call has a timeout (`call_timeout_seconds`, 1800
  seconds by default). Past it, the Run fails outright; it is not paused. Split the Order. Do not raise the timeout first.
- **Put Orders that change the same files through one at a time.** Parallel Runs each start from the branch head at the
  time they start. The one merged later hits a conflict, is sent back to the implementer to resolve, reviewed again and
  checked again.
  Each extra round costs time and tokens. Work is sent back at most 2 times; if it still does not merge, the Run fails. So:
  approve one such Order, wait until it is merged, then approve the next.
- Orders that have nothing to do with each other (different pages, different folders) can be approved together and run in
  parallel.
- Shared things (the route table, shared components, entry files) collide most. Do them alone in one Order first, then put
  through the Orders that depend on them.

## 13. Run and watch

```bash
sia serve                 # stays up: dispatches approved Orders and waits for the next (parallel_attempts must be over 1)
sia serve --until-idle    # stops and reports when the work at hand is done
sia status                # where each Run is, the queue, paused gates, today's tokens
sia inbox                 # what waits for your answer or approval
sia stop                  # stop all Runs; workspaces are kept
sia resume                # resume the Runs stopped partway
```

To keep `serve` running after you leave the terminal, put it in the background the system's own way (for example
`setsid nohup ... &`), and redirect its log to a file. Stop it with `sia stop`. Do not kill the process directly.

**Events**: `<home>/kernel/records/events.jsonl`, one JSON object per line, append only. The ones you will read most:

| Event | Meaning |
|---|---|
| `order_opened`, `item_approved` | Order filed, approved |
| `attempt_started`, `attempt_paused`, `attempt_ended` | Run started, stopped partway, ended (see `status` and `reason`) |
| `call_started`, `call_finished` | One agent call (with role and Station) |
| `candidate_checks_started`, `candidate_checks_passed` | The Kernel starts the check command, and it passed |
| `project_check_handed_back` | The check failed; work goes back to the implementer |
| `project_merge_conflict` | Merge conflict; work goes back to the implementer |
| `program_exhausted` | A program reached its plan usage or token limit |
| `line_installed`, `line_back` | A Line package was installed, or went back to the previous copy |
| `config_reloaded`, `config_reload_failed` | The dispatcher read the config again, and it worked or failed |

`summary.md` in the same folder is a plain-language summary. Each Run's workspace is in `<home>/work/<Run id>/`, and its logs
are in `<home>/kernel/runs/<Run id>/`.

**Read-only console**: in the console repository (not in the Kernel), one command starts a web page with a passcode:

```bash
python3 <console repo>/tools/serve.py <home> --port <port> --passcode-file <passcode file> --line <pkg>/line/console.json
```

- By default it binds only `127.0.0.1` (`--bind` changes it). To watch from another machine, forward the port to your
  machine with an SSH tunnel. There is no HTTPS: bound to an outside address, the passcode travels in clear text.
- Passcode file: its mode must be 600 and the passcode at least 12 characters, or it does not start. The user puts the
  passcode there in person. Do not share it with anything else, and do not write it into any document.
- There is no write interface at all. After 5 wrong tries from one address, it waits 60 seconds.
- It reads the home again every 5 seconds, and draws each part of the timeline with the names and colours in
  `console.json`.

## 14. Config reference

The Kernel config is `<home>/kernel/config.json`, one JSON object. Only the decision maker writes it. If you change it while
`serve` runs, the dispatcher reads it again by itself.
If the change breaks it, the dispatcher keeps using the config from before and records `config_reload_failed`.

### Required

- `limits` (object): `per_attempt_usd` and `per_attempt_minutes` are both required, both numbers over 0. No defaults. Time
  counts only while the Run is really running. Example: `{"per_attempt_usd": 5, "per_attempt_minutes": 120}`.
- `agent` (object): which programs to use; see `agent.slots`. Example: see below.
- `github` (object): where the Order queue is: `{"kind": "gh", "repo": "owner/repo"}` or `{"kind": "local"}`. Example:
  `{"kind": "local"}`.
- `decision_maker` (object): the decision maker's channel. A real person uses `{"kind": "cli"}` (replies through
  `sia inbox` and the commands around it). Example: `{"kind": "cli"}`.

### Seats and programs

- `agent.slots` (non-empty list): each entry says which program each of the two roles uses: `claude-code`, `codex`,
  `opencode`. The optional `agency` (a project name or `sia`) keeps that seat for one project only. No other field is
  accepted. Example: `[{"implementer": "opencode", "reviewer": "opencode"}]`.
- `parallel_attempts` (integer, at least 1, default 1): at most how many Runs at once. With 1, `serve` exits when its work is
  done and does not stay up. Seats are used in turn: with one entry in `slots` and 4 here, all 4 Runs use that entry's
  programs. When a seat has `agency`, the number of entries in `slots` must equal this number exactly, this number must be
  over 1, and at least one seat without `agency` must stay for SIA. Example: `2`.
- `models` (object): sets the model for **Claude Code** agents. You can write `implementer`, `reviewer`, `triage`,
  `keeper`. `stations` is `{a Station's node id: model name}`, and a per-Station model wins over a per-role one. `codex` is
  `{"implementer": ..., "reviewer": ...}` for the same four roles, for Codex agents. OpenCode's model is in
  `opencode.model`. Example: `{"reviewer": "<model>", "stations": {"plan": "<model>"}, "codex": {"implementer": "<model>"}}`.
- `program_env` (object): extra proxy variables per program. Programs: only `claude-code`, `codex`. Variables: only
  `https_proxy`, `http_proxy`, `all_proxy`, `no_proxy` (either case). Values may only point at a local port. Example:
  `{"codex": {"https_proxy": "http://127.0.0.1:7890", "all_proxy": "socks5://127.0.0.1:7891"}}`.
- `plan_limits` (object): at most how many calls each program makes in each Run, 80 by default. Example:
  `{"opencode": {"per_attempt_calls": 120}}`.
- `pause_after_failures` (integer, at least 1, default 5): after this many Runs in a row fail for one program, dispatch of new
  work to it pauses until `sia unpause`. Example: `5`.
- `self_resume` (object, on by default): a stopped Run resumes by itself once the cause has passed (the Kernel process exited
  unexpectedly, the system ended it, GitHub could not be reached; ADR-0033). `enabled` is true by default; `max_per_run` is
  at most how many times a Run resumes by itself, 3 by default; `backoff_seconds` is the wait from the second time on, 60 by
  default, then times 4 each time. Runs a person stopped, and Runs at a limit, never resume by themselves. A wrong value
  counts as off. Example: `{"enabled": false}`.

### OpenCode (Linux)

When a seat uses `opencode`, this section is required:

```json
{"opencode": {
  "binary": "<absolute path of the opencode program>",
  "provider": "gateway",
  "model": "<model>",
  "base_url": "https://<gateway-url>",
  "api": "responses",
  "key_file": "<home>/kernel/model.key",
  "limits": {"per_call": 1000000, "per_run": 5000000, "per_day": 20000000}
}}
```

- `binary`: an absolute path, and the file must exist. Its folder must be a system folder or be in `sandbox_read`, or the
  sandbox cannot see it and SIA refuses to start.
- `provider`: a name you choose: lowercase letters, digits, hyphens.
- `model`: the model's name on the gateway.
- `base_url`: must start with `https://`, with no user name and no query string.
- `api`: `responses` (default) or `chat`: which interface the gateway offers.
- `key_file`: an absolute path. The file must be your own regular file, mode 600, one line, no spaces. It cannot go through
  a symbolic link, and cannot be in a folder agents can read (inside the SIA home it can only be under `kernel/`).
- `limits`: `per_call`, `per_run` and `per_day` are all required, integers over 0, in tokens. The Kernel counts them where it
  forwards, and resets them every day by the local date.

OpenCode in the sandbox has no network and never gets the key. It connects to a local port in the sandbox, and the Kernel,
outside the sandbox, puts in the real key and forwards to the gateway.

### Sandbox and timeouts

- `sandbox_read` (list of absolute paths): Linux only. Extra folders or files the sandbox can see read-only (the program
  itself, build tools, dependency caches, read-only reference source). Each must exist, be normalized, and not go through a
  symbolic link. It cannot be or contain the user's home folder, the SIA home or the Kernel code folder, and cannot be inside
  the SIA home. It cannot be in `/etc`, `/run`, `/proc`, `/sys`, `/dev`, `/root`, or in `.ssh`, `.config`, `.claude`,
  `.codex`, `.gnupg`, `.docker`, `.aws` under the home folder. Example: `["<tools folder>", "<reference source folder>"]`.
- `call_timeout_seconds` (number over 0, default 1800): the timeout of one agent call. Past it, the Run fails. Example:
  `2400`.
- `checks_timeout_seconds` (number over 0, default 600): the timeout of the check command. Example: `900`.

### Projects and Lines

- `projects` (object): `{project name: {"repo", "branch", "check", "queue", "goal", "line"}}`. Write it with
  `sia project onboard` or `sia project add`. `check` is a list of arguments. `queue` is `sia` (the default: Orders are filed
  in SIA's queue and point at the project by label) or `own`. `goal` is a piece of text. `line` is the installed Line this
  project uses (`sia project line`); without it, the project follows `line` below. One mistake anywhere, and no project's
  Orders are dispatched. Example: see section 10.
- `line` (string): which installed Line the Runs of projects that name no Line of their own use. Without it they use the
  default Line. Example: `"page-port"`.
- `remote_checks` (object): before the merge, sends the tree to be merged over `ssh` to another machine and checks it again in
  `bwrap` there. See below.

One entry of `remote_checks`:

```json
{"remote_checks": {"build-linux": {
  "host": "<alias in the ssh config>",
  "root": "<absolute path on that machine, at least two levels>",
  "command": ["bash", "tests/remote-check.sh"],
  "read": ["<folder that machine should see read-only>"],
  "minutes": 15, "tree_mb": 50, "disk_mb": 2000,
  "required_for": ["my-app"],
  "unreachable": "block"
}}}
```

The name and `host` are lowercase letters, digits and hyphens, starting with a lowercase letter. `host` can only be an alias
in the `ssh` config. `minutes` is at most 600, `tree_mb` at most 1024.
`required_for` lists project names (or `kernel-line`): these must run it before they merge. `unreachable` is `block` (the
default: if it cannot connect, the Run stops partway; when it is fixed, `sia resume`) or `allow` (let it through, and the
delivery note says "not verified").
There are three results: passed, failed (work goes back to the implementer), and not verified (cannot connect, or the
environment on the other end is wrong). No other field is accepted. A mistake turns off only this entry, but a required
entry with a mistake counts as "not verified".
Also, in the default Line, if the Order body has a line of its own `远程检查：<name>` ("remote check: <name>"), the
implementer is told it can ask for this check during the Run (by writing `{"remote_check": "<name>"}` in
`.sia/result.json`), at most 3 times per Run. SIA's own part looks for that Chinese line as it is written. When the Run goes
by a Line package, the prompt does not carry this note. Whether the request works then is not checked.

### What SIA uses for itself (usually off when you build a project Line)

- `kernel_line`: lets SIA change its own Kernel. Off by default. Fields: `enabled`, `approver` (`coordinator` / `shadow` /
  `checks`), `publish`, `base_branch`, `branch_prefix`, `max_waiting`, `per_day`, `require_guard`, `checks_timeout_seconds`,
  `tests_start_within_seconds`, `core_tier`, `scope`, `core_trap`, `suite_names`. A mistake counts as off. Not available on
  Linux. Smallest example: `{"enabled": true}`.
- `keeper`: the keeper (ADR-0026). It starts an agent on a timer to do routine work, which is done only after the Kernel
  checks it. Off by default. Fields: `mode` (`off` / `shadow` / `on`), `interval_minutes`, `allow`,
  `max_actions_per_round`. Approving Orders (ADR-0032): `orders` (`off` / `advise` / `act`; advise only records the verdict
  and a person decides; act does what the verdict says, and also needs `mode` `on`), `orders_per_round`, `orders_per_day`.
  A mistake turns the whole thing off. `allow` no longer lists `approve_order`. It needs `parallel_attempts` over 1.
  Smallest example: `{"mode": "on", "orders": "advise"}`.
- `picking`: SIA picks its own work when the queue is empty. Off by default. Fields: `enabled`, `auto_approve`,
  `auto_approve_per_round`, `max_drafts`, `max_open_items`, `max_empty_rounds`, `max_failed_items`, `goal_repo` (optional:
  `"owner/repo"`, the private repository where the owner sets the goal and answers picking's questions; see the appendix of
  ADR-0024). Do not turn it on in a deployment that runs only a project Line. Smallest example: `{"enabled": true}`.

A Linux config that runs only a project Line is the one in "Quick start 2" of [operator-guide.zh.md](operator-guide.zh.md),
plus `projects` and `line`.

## 15. Update a running deployment

Three things each have their own command. None replaces another:

- **Line package**: `sia line install <pkg>`. Runs that start afterwards use the new one; `sia line back <name>` goes back.
- **Kernel**: `sia switch-kernel <tag or commit> --repo <Kernel repo>`. Give `--repo` the first time; it is remembered after
  that. Runs in progress finish on the Kernel they started with. The running dispatcher switches to the new one by itself at
  its next round, so work does not stop. When the two Kernels' state formats differ, it drains instead (exit status 3): no
  new work is dispatched, and it switches once the running Runs have stopped. `--back` goes back to the previous one.
- **SIA's own part**: `sia switch-sia <commit or tag> --repo <repo>`. Refused while a Run is in progress or stopped partway,
  or while `serve` runs: first `sia stop`, and `resume` to the end or `abandon` the Runs stopped partway. Before the switch it
  runs the full check, and one step really calls a model, so the gateway and the key must work first. If the check fails,
  nothing is switched. `--back` goes back to the previous version.

**The rule of order: switch the Kernel first, wait until the dispatcher has moved over, then write config entries only the
new Kernel knows.**
The dispatcher reads the config with the rules of the Kernel it runs at that time. If you write a new key first, the old
Kernel does not know it: it records `config_reload_failed` and keeps running on the config from before, as if the new key
were not there.
If the dispatcher restarts at that moment, it may not start at all. So:

1. `sia switch-kernel <new version>`;
2. confirm the switch with `sia status` or `kernel_switched` in the events, and wait until the dispatcher starts its next
   round;
3. only then change `config.json`. It takes effect when you see `config_reloaded`.

The other way round: before you roll the Kernel back, first remove the config entries only the new Kernel knows. `line` in a
project's registration is one of them. An old Kernel that does not know it reports no error, but has the project use the
default `line` in the config. If you run `sia project add` for that project on the old Kernel, it also deletes the `line`
from the registration. After you are back on the new Kernel, write it again with `sia project line`.

After you swap in a Kernel that knows a project's own Line, two messages change in a home whose config has a default `line`,
and nothing else changes: `sia project list` says, after a project that follows the default, that it uses Line X as the
home's default; and after `sia line install`, the hint says to set a project to use it with
`sia project line <project name> <name>`, and no longer says to write `"line"` in the config.

On a machine without a guard (Linux, for now), a broken new Kernel is not switched back by itself. Watch it for a while after
the switch.
Do not switch commits directly in the code folder that is running: with a Run going, the processes read half-switched code.
Use `switch-kernel`. It stores a separate copy.

## 16. Troubleshooting

First look at `sia status`, then at the last few events of that Run in `events.jsonl`. The cases below really happened.

**Right after the package is installed, every Run fails as it starts, with a reason saying the stations in the Line package
are not valid: `'utf-8' codec can't decode byte ...`**
When you pack with `tar` on macOS, the system adds a companion file `._<file name>` for every file.
`stations/._page-plan.json` also ends in `.json`, so it is read as a Station. Its content is binary, and the whole package
cannot be used.
`._*` files under `tools/` do not make the package fail, but they are listed in the prompt as scripts. Turn this off when you
pack, then install again:

```bash
COPYFILE_DISABLE=1 tar -czf line.tgz -C <pkg> line
```

After copying it over, first look with `find <pkg>/line -name '._*'`. It should find nothing.

**A Run fails because one call took longer than the timeout for a single call**
The Order is too big: the agent cannot finish it in one go at one Station. This happens most at the first Station
(analysing the whole app). It is a failure, not a pause: the Kernel takes back the approval and adds `sia-failed` to the
Order.
Split the Order into one per page or one per feature, and approve again (`sia approve` removes `sia-failed`). Raise
`call_timeout_seconds` only once you are sure the Order is small enough.
Another case looks the same: when the gateway address or the key is wrong, OpenCode does not report an error at once. It
retries until the timeout, and the token count stays at 0 all that time. If tokens are still 0 a few minutes after the start,
`sia stop` and check the address and the key.

**A Run fails on a timeout, and that Station's output file is empty**
The plan usage on the model's side is used up (the gateway answers 429 and says when it resets). OpenCode reports no error and
retries until the call's timeout, so it looks just like "the Order is too big".
How to tell: look at that Station's `.out` file under `<home>/kernel/runs/<Run id>/`. If its size is 0, the Order is not the
problem. Wait for the plan usage to reset, then approve that Order again.
For now the Kernel cannot recognise this case (it does not pause by itself and resume when the time comes); a person has to
watch. Putting the Orders in question through one at a time also spreads the usage out.

**A Run is sent back again and again, and the events say `project_merge_conflict`**
Two parallel Runs changed the same files. The one merged later is sent back to resolve the conflict, reviewed again and
checked again. If it still does not merge after being sent back 2 times, it fails.
Let the ones already running finish. After that, approve such Orders one at a time (section 12).

**A failed check is sent back, and the events say `project_check_handed_back`**
Read the end of the check output in the reason it was sent back. If it is an environment problem (the tools folder is not in
`sandbox_read`, an environment variable is not given in the check command, a dependency needs the network), agents cannot fix
it, and it fails after being sent back twice:
fix the Kernel config or the check command. The check script must say what is missing when the environment is missing
something.

**`sia status` says dispatch to a program is paused because it reached the daily limit, or its plan usage is used up**
OpenCode's tokens reached `opencode.limits.per_day`. The Runs in progress stop the way `sia stop` stops them, and the program is paused until
the next local midnight. Then the running `serve` goes on by itself. This does not count as a failed Run, and the approvals
are kept.
To resume sooner, raising `per_day` alone is not enough. The pause is recorded in `<home>/kernel/state/programs.json` (one
entry per program, with `until`), and the Kernel has no command to clear it.
From the code: if the decision maker runs `sia stop`, raises `per_day`, deletes that program's entry from this file, and then
runs `sia serve`, work resumes. This step edits the Kernel's store by hand and is **not checked** (it was never really run).
Back it up before you change it.
Today's tokens used are recorded in `<home>/kernel/state/tokens.json`. Do not edit it to get around the limit.
If the limit reached is `per_call` or `per_run`, that Run stops at its resource limit: raise that limit, then `sia resume`.
If Runs hit `per_run` often, the Order is most likely too big.

**`sia status` says dispatch is paused after N Runs in a row did not succeed**
The last `pause_after_failures` Runs of one program all failed. First read the reasons (most often the same one: a broken
package, a wrong check environment, an unreachable gateway). After you fix it, `sia unpause`.

**The console shows fewer seats than `parallel_attempts`**
The console draws one seat per entry in `agent.slots`. With one entry in `slots` and `parallel_attempts` at 4, the Kernel
really runs 4 Runs at once (the seats are used in turn), but the console draws only 1 row.
Write `slots` out in full (the same entry 4 times) and they agree.

**`config_reload_failed` appears in the events**
While `serve` was running, the config was changed into something the Kernel does not accept. The dispatcher keeps running on
the config from before, so it looks as if the change did nothing. The event's `reason` says what is wrong.
Common causes: broken JSON; a key the current Kernel does not know yet (`switch-kernel` first, see section 15); a path in
`sandbox_read` that does not exist; an unknown field in `slots`.
Fix and save it. When you see `config_reloaded`, it is back to normal.

**A project's Order is approved but not dispatched**
`sia status` says why: `projects` has a mistake; the project the Order points to is not registered; the Line in the project's
registration is not installed (it says project X's Line Y is not installed yet, and only that project's Orders are held); a
default `"line"` is written in the config but not installed (the Orders of every project that names no Line of its own are
held). With `parallel_attempts` at 1 and `serve` already exited, nothing is dispatched either: `sia serve` again.

**A Run fails, and the reason says this version of SIA may not know Lines yet**
SIA's current version in the home is too old to understand Line packages. Use `sia switch-sia` to switch to a version that
knows Lines. When you make a new home, make sure before the first Run that `sia/` in the code folder is the right version.

**A Run fails because the copy to be pushed does not match the one the reviewer reviewed**
The definition has no `review_copy` gate before the review Station, or the implementer changed the work copy again after the
review. Add the gate (section 3).

**The review clearly said pass, but the Run still ends as failed**
The Kernel accepts only the verdict written into `.sia/result.json` in the review round (the round whose prompt starts with
code-review). If the model did not write it in the first round and added it later, it may not be accepted.
This is where a model change most often wastes a Run: first use a very small Order to confirm that the review Station hands in
`verdict` in one go.

**`sia switch-sia` is refused, or stops at its self-check**
It refuses while a Run is in progress or stopped partway. The self-check really calls a model once: if the gateway cannot be
reached, it hangs at that step until the timeout.

## 17. Checklist

Writing the package:

- [ ] `name` in `definition.json` is lowercase letters, digits and hyphens, and matches `line` in the project's registration
  (or the default `"line"` in the config)
- [ ] every node `id` is well formed and not a reserved name; every `seat` is written
- [ ] the Station a review Station uses has `"reviews": true`; the review Station has `reject_to` and `max_reworks`
- [ ] there is a `review_copy` gate before the review Station
- [ ] `inputs` / `outputs` of neighbouring Stations match; the first Station takes only `request`
- [ ] every node's role has a prompt in `definition.roles.json`
- [ ] in the prompts: which file to hand over, where, in what format; outputs are paths only; resolve the Kernel note mark
  (`内核说明`) first; the implementer runs the check command itself
- [ ] the `id`s in `console.json` match the node `id`s
- [ ] the package was read with the command in section 7, and it printed "usable"

Writing the check:

- [ ] the check script is in `line/tools/`, not in the project repository
- [ ] an empty project, an empty implementation, and a promise with no code all fail the check (try each once)
- [ ] no network, nothing written into the project folder, a clear failure when the environment is missing something
- [ ] it really passed once under the target machine's sandbox conditions

Deployment:

- [ ] Kernel config: `limits`, `agent.slots`, `parallel_attempts` (over 1 to stay up), `github`, `decision_maker`
- [ ] with OpenCode: the `opencode` section is complete; the key file is mode 600, under `<home>/kernel/`, put there by the
  user in person
- [ ] `sandbox_read` includes: the program itself, build tools, dependency caches, the reference material the Orders read
- [ ] `sia project onboard ... --dry-run` was read for what it would do, then run once for real; run again, it says nothing
  was changed
- [ ] the project and the check command are registered; the project's content is pushed into the repository
- [ ] `COPYFILE_DISABLE=1` was used when packing; there are no `._*` files on the target machine
- [ ] `sia line install` (or `--line` in onboard); `sia line list` shows it and says this project's work uses it
- [ ] `sia status` reports no problem with the config, the projects or the Line

The first Order:

- [ ] it does one page or one feature only; the body gives the absolute path of the material, the acceptance conditions,
  and what not to do
- [ ] first run only this one with `sia serve --until-idle`, and watch it go through every Station, pass the check, and
  merge
- [ ] break one thing on purpose (for example, leave a TODO) and confirm the check sends it back
- [ ] the token count in `sia status` matches the gateway's
- [ ] only then keep it running; approve Orders that change the same files one at a time
