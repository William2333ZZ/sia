# ADR-0025: SIA takes Orders for outside projects and delivers them to that project's repository

Status: **adopted** (2026-12-10; the decision maker ruled on six tradeoffs, see the end). The user's own words:
"你就是应该跑通这个，从自举到迭代其他项目" ("you should just make this work end to end, from bootstrapping to
iterating on other projects").

## Context

Today every Run works on SIA's own copy. The work copy is a copy of the current version (`version_flow.prepare`),
and the checks always run the unit tests in `sia/` (`candidate_checks.CHECK_COMMAND`).
After review passes, the self-change check runs, the candidate is swapped in as the new version, and it is mirrored
as a PR on `sia-live` (ADR-0014, 0016, 0018). Outside projects have no path.
The Kernel Line (ADR-0023) has already shown that this path works: "another kind of Run, whose work copy is another
repository, whose product is a PR to that repository, and where only the Kernel pushes". This record adds a third
kind of Run on that model.

## Decision

### 1. Data: projects are registered in the Kernel config, and an Order points to a project with a label

- Add `"projects": {"<name>": {"repo": "owner/repo", "branch": "main", "check": ["npm", "test"]}}` to the Kernel
  config `config.json`.
  Only the decision maker writes it, with
  `sia project add <name> <owner/repo> --check "<command>" [--branch <branch>]`; an instance in its sandbox cannot
  write the config (ADR-0006). Without `projects`, everything stays as it was.
- Orders are still filed in the SIA repository and still approved by the decision maker (the entry point does not
  change; the first version of #178 allows this). An Order with the label `project:<name>` is work for that
  project; an Order without that label is a SIA self-change, as before.
  On approval, the lock record (the lock in `kernel/state/items.json`) **always** gets a `project` key: the project
  name, or `null` (SIA self-change). A new lock after the body is edited keeps the old value. Changing the label
  afterwards does not change which project the Order belongs to.
  A lock **without** this key (older than this feature) is always taken as a SIA self-change; the current label is
  not read. A label that points to a project that is not registered: the Order is not dispatched, and `sia status`
  says why.
- Registration checks: the owner and the repository name do not start with `-` or `.` and do not contain `..`. Each
  segment of the branch is a plain name (it does not start with `.`, does not end with `.` or `.lock`, and does not
  contain `..`, `@{` or a newline), is not `HEAD`, and is not under `sia/` (ignoring case).
  Only one name may be registered for the same branch of the same repository (the two land locks would block each
  other).
- The Run record gets a `project` field. For a project Run, `sia status`, `sia inbox` and the triage material write
  "项目 X" ("project X"). A SIA self-change Run is written exactly as before (with no project registered, the triage
  material does not change at all).

### 2. The Run's workspace and checks

- Start: the dispatch loop only looks up the registration and records which project this Run belongs to. It **does
  not go to the network and does not touch the project repository**. Any error there is only recorded as this Run
  being refused (`project_refused`); it does not affect the dispatch loop or SIA's own Runs.
  Fetching the repository and checking it out both happen in this Run's own supervisor process. The Kernel keeps a
  bare mirror of each project's repository in its own storage (`kernel/state/projects/<name>/mirror.git`), fetches
  the target branch with the Kernel's GitHub login, and lays out the commit of that moment (recorded as
  `base_commit`) as the work copy.
  If the fetch fails (no network, repository unreachable), this Run pauses and `sia resume` carries on; only a
  problem with the tree itself (an unsafe path) counts as a failure. An empty repository (the remote has no refs at
  all): the work copy is an empty directory and `base_commit` is empty; at merge time the Kernel first pushes an
  empty starting commit to create the target branch, so that the PR has a target.
  A repository that has other refs but not the registered branch (most likely the branch name was registered
  wrong) is not taken as empty: the Run refuses to start and lists the branches the repository has.
  `sia project add` also checks this once, and only warns.
  No read-only Kernel files are laid out (`ownership.overlay` is not done), and the ownership check is not done (the
  project has no Kernel files).
- Orchestration is unchanged: the supervisor still runs `sia/workflow.py` from SIA's current version. A project
  Run's orchestration input has one more key, `project`; a SIA self-change Run **does not have this key** (it is not
  null):

  ```json
  {"mode": "work", "request": "…", "item": {…}, "history": […],
   "project": {"name": "front", "repo": "someone/sia-front", "branch": "main",
               "check": ["npm", "test"], "check_text": "npm test", "empty": false}}
  ```

  | Key | Type | Meaning |
  |---|---|---|
  | `name` | string | The registered name; also the part after the colon in the Order label `project:<name>` |
  | `repo` | string | `owner/repo` on GitHub |
  | `branch` | string | The target branch for delivery |
  | `check` | array of strings | The check command the Kernel runs (argv). Only the registered one; it is never read from the project repository |
  | `check_text` | string | The same command written as one line, for prompts to use directly (the implementer and the reviewer both need to see what the check command is: a command like `npm test` runs scripts in the repository, so changing those scripts changes the check) |
  | `empty` | boolean | The project repository had no commits yet when the Run started (the first Order) |

  **SIA's side has to go along**: when the software development Line sees `project`, its prompts do not mention
  SIA's own files and check command, and give the project's check command instead. The reviewer must be told the
  check command, and must review a change to the scripts the check uses as a change to the check (this is work in
  SIA's own part, in a separate Order).
- Checks: `run_checks` and the candidate checks after the work is handed in for review both run the registered
  `check` command. Identity, sandbox, timeout and stop work as today (`candidate_checks.run`, with only the fixed
  command swapped for the project's).
  The verdict reads only the exit code (a project does not always use unittest, so "at least one test ran" is no
  longer required). The timeout and the output limit are the same as for SIA self-change checks.
- The self-change check, swapping in the current version, and publishing to `sia-live`: **none of these are done**.
  A project's product is not a new version of SIA.

### 3. Delivery: the Kernel pushes a branch, opens a PR, and merges once the checks pass

- After review passes: the Kernel commits the candidate as a child of `base_commit`, pushes it to `sia/<Run id>` in
  the project repository, and opens a PR to the registered branch. The PR body follows the format of ADR-0018 (the
  Order, the programs of the two sides, the review verdict, the check results).
- **The tree that was checked is the tree that is pushed**: the Kernel's git is always isolated
  (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM`, `GIT_ATTR_NOSYSTEM`, no global attributes or ignore files,
  no hooks), and it runs no filters.
  `kernel/projects.py` itself turns a tree into a directory and a directory into a tree (`ls-tree` + `cat-file`;
  `read-tree` + `hash-object --no-filters` + `update-index`). It does not use `git archive`, so `export-ignore` in
  `.gitattributes` and line-ending conversion have no effect.
  Laying out a tree runs outside the sandbox, so writing a file only creates a new file and never follows a
  symbolic link (`O_EXCL|O_NOFOLLOW`). The whole tree is checked first: paths that have the same name after
  normalising (ignoring case, NFC) are always refused. On APFS they overwrite each other, and a link paired with a
  file of the same name can write outside the directory.
  A name that cannot be written to disk (not UTF-8, and the like) makes the tree bad: it fails clearly and names the
  path.
  There is an invariant test: store a directory as a tree and lay it out again, and it matches byte for byte and
  mode for mode (symbolic links, the executable bit, and tracked files that are ignored all included).
- When the candidate is stored, the index is first read as the tree of `base_commit`: tracked files stay tracked;
  only files that are new and also ignored by the project's own `.gitignore` are left out (`node_modules/` and the
  like). The Kernel excludes only `.git` and `.sia` (ignoring case).
  **The reviewer's review copy and the work copy fingerprint use the same exclusion rule**: the reviewer sees every
  path that changed in the pushed tree (SIA self-change Runs are unchanged and still use `ownership.NOISE`).
- Before merging, the Kernel holds this project's land lock (one per project,
  `kernel/state/projects/<name>/land.lock`) and fetches the target branch:
  - Unchanged: merge the PR.
  - Another Run has merged into it: in the mirror, `git merge-tree` (at the object level, keeping modes and symbolic
    links) does a three-way merge of "`base_commit` -> candidate" onto the new branch head. The merged tree **goes
    through the shape checks again** (the three kinds in section 4) and then the checks run. If it does not merge,
    the work is sent back to the implementer (the work copy is the new branch head with conflict markers), sharing
    the send-back limit, as in ADR-0016.
  - After the checks finish and before the push, fetch once more: if the branch head moved again, go back, merge
    again and check again (at most 3 times; if it moves again, pause). A combination that was not tested is never
    merged.
  - The stop marker is read while waiting for the lock, after getting the lock, and before the push. The check stage
    only reads it and does not clear it; the side that handles the stop clears it.
  - If the supervisor process exits unexpectedly during delivery (including while it is still waiting for the
    lock), this is handled as a pause, and `sia resume` carries on with delivery. When the work is sent back to the
    implementer, the content is put in place first and the state is saved after.
  - Any unexpected error in the project stage is caught in the Run, which ends as a pause with the workspace kept;
    it does not reach the supervisor or the dispatch loop.
- Review not passed, checks failed, or send-back limit reached: the PR is closed with the reason, and the project
  branch is not touched.
- After the merge, the Order in the SIA repository is closed, with today's `settle_item`. If the merge stage cannot
  reach the project repository, this Run stops halfway (status says so), and `sia resume` carries on with delivery.

### 4. Sandbox and credentials (nothing is loosened)

- The work copy, the review area and the instance state directory are where they are today, under `work/` in SIA's
  home directory. Write access is still only to an instance's own area; it cannot read the rest of SIA's home
  directory, the Kernel, or other projects' mirrors.
- **Credentials**: only the Kernel pushes, opens PRs and merges, with its existing GitHub login. Instances get no
  GitHub credentials: the live setup now stores Claude's own login, and instances cannot read the keychain anyway
  (#22).
  With the keychain on (`keychain=True`, the instance holds the user's full GitHub login, ADR-0010), a **project Run
  with a real program refuses to start**, so that an instance cannot push to the project repository directly and
  get around review (a fake program for tests does not count).
  The check uses the program **actually assigned** to this Run (before one is assigned, every program the config
  could assign), and is made again at every start and every resume.
  - Measured (2026-12-10, `launcher.run_sandboxed`, recording exit codes only and printing no output): with the
    keychain off, in an instance `gh auth status` gives 1, `gh auth token` 1,
    `security find-internet-password -s github.com` 44, reading gh's `hosts.yml` 1, and `git ls-remote` on the
    private SIA repository (without credentials / through gh's credential helper) 128 both: no GitHub credentials
    can be had.
    With the keychain on, all six give 0, so this gate is needed.
- **Toolchains**: the first version supports node only and **adds no new sandbox access**. `/opt/homebrew` is
  already readable; the npm cache is in the instance's fake home directory and is downloaded again on every call
  (slow, but not shared across Runs).
  rust needs new read-only access to `~/.cargo/bin` and `~/.rustup`; that goes to the user separately, later.
  - Risk: dependency install scripts (npm postinstall and the like) run in the sandbox. They can read and write what
    the instance can (its own area, the toolchains) and can reach the network through the proxy, so they can send
    **this project's code** out. They cannot read the user's other files, and cannot write anywhere else.
- **Network**: as today, only the proxy at 127.0.0.1:7890, and no other local port. The check command can also reach
  the network (npm install needs it); a project that does not want its checks on the network has to commit its
  dependencies to its repository.
- **Three kinds of candidate that are sent back, and refused if they are touched again** (the same approach as for
  touching Kernel files, sharing the send-back limit):
  - It changes any file under `.github/`: the branch the Kernel pushes would trigger GitHub Actions in the project
    repository, and a workflow the instance wrote could use the project repository's secrets;
  - It adds or changes a symbolic link whose target starts with `/` or has a `..` segment (the first version allows
    only links that point down; judging by the literal text would be fooled by chained links such as `d/b -> ..`):
    the Kernel, reading the candidate outside the sandbox, would follow it and read somewhere else;
  - The last two kinds (and paths with the same name after normalising) are checked on the **whole tree**, not only
    on the changes. Ones that are already in the repository, or that others merged in during the work, fail at once
    with an explanation; the implementer is not asked to delete other people's things;
  - It has submodules (`.gitmodules`, or git submodule entries): they would make the Kernel fetch other
    repositories.
- **Pause on consecutive failures**: failed and voided project Runs count, like SIA self-change Runs, toward the
  consecutive failures kept per program.

### 5. Parallel work, triage, picking, the question channel

- Several Orders for the same project can be worked on at the same time: each Run has its own `base_commit` and
  branch, and at merge time it takes the lock and does a three-way merge as in section 3 (ADR-0016's approach,
  reused directly, with the source of truth moved from the version store to the project branch).
- Follow-up Orders, specs and locked Orders created in a project Run get the same `project:<name>` label from the
  Kernel automatically, and their locks record the same project.
- Triage, the question channel, the inbox and status all work as usual, without splitting by project; the triage
  material and the picking material give the project name. In the first version picking **picks only for SIA
  itself**, and does not file Orders for outside projects.

## Steps, and how each step is checked

| Step | What | How it is checked (always with fake agents and a fake GitHub) |
|---|---|---|
| 1 | Project registration: `sia project add/list`, config checks, parsing the Order label, the project in records | An unregistered project is not dispatched; without `projects` the full test suite does not change at all |
| 2 | Workspace and checks: mirror, checkout at `base_commit`, the project's check command, skipping the version swap | A fake project repository (with a script like `npm test`) completes one Order; SIA's version store and `sia-live` do not change by a single byte |
| 3 | Delivery: push the branch, open the PR, merge; send back on `.github/`; refuse with the keychain on | The fake GitHub shows the PR merged into main; an instance in the sandbox fails to push to the project repository (tamper test) |
| 4 | Parallel: two Orders on the same project at the same time, one does not merge and is sent back | Both Orders that merge go into main; the conflicting one is sent back and then merged |
| 5 | Live rehearsal (done by the decision maker's proxy) | On a real empty repository, a real implementer does a minimal Order; after the merge a person looks at it |

Existing modules changed in steps 1-4: `workflow_host` (workspace, checks, orchestration input), `version_flow.drive`
(project Runs take the new branch), `candidate_checks` (the command can be swapped), `supervisor`/`cli` (new
commands, status), `github_channel` (a channel per project), `launcher` (read access for step 5).
`launcher` is not changed (the first version adds no access). A new file, `kernel/projects.py`, holds registration,
mirrors and delivery. These are all in FROZEN and go through the existing Kernel change path.
Off by default: without `projects`, the behaviour and the full test suite do not change at all, and tests guard
this.

## Not verified

- GitHub branch protection: when the target branch requires approvals or status checks, the Kernel's merge is
  refused. Today this pauses as "delivery did not succeed"; it has not been tried on a real repository.
- A PR closed by a person: if a person closes the PR the Kernel opened before it is merged, resume opens a new one.
  Whether that is the right behaviour after a person closed a PR has not been tested.
- The whole resume path: the pause in each stage has tests, but "paused in the merge stage -> machine state changed
  -> `sia resume`" has not been run end to end.
- Very large files and very large repositories: laying out a tree as a directory reads the whole tree's content into
  memory at once (`cat-file --batch`); repositories of several hundred MB have not been tried.
- Remaining race: between the last re-fetch before the push and `gh pr merge`, the target branch can still move
  (`--match-head-commit` guards only the PR's head, not the target branch). The combination merged then has not
  been tested; the project's own branch protection is the backstop.
- How parallel dispatch treats recovered Runs (the supervisor died during delivery and the Run was recorded as
  paused): not reviewed on its own.
- A crash after review passes and before delivery starts (the short `_after_review` stretch): resume makes
  `k._drive` run the work stage again. The result of that rerun has not been tested.
- On a send-back to the implementer, before `_fill` replaces the work copy's content: whether the previous stage's
  instance process group is really all dead has not been checked.
- The live rehearsal (step 5) has not been done yet.

## Tradeoffs and the decision maker's rulings (2026-12-10)

1. **Where Orders are filed**: A. In the SIA repository, pointed at the project with a `project:<name>` label
   (recommended: one inbox; approval, triage and picking need no new entry point). **Ruling: A.**; B. In the
   project's own repository, with the Kernel watching several repositories (project people can file Orders
   directly, but every entry point has to redo approval and locking).
2. **Who presses merge**: A. The Kernel merges by itself once the checks pass (recommended: consistent with
   ADR-0018, and needed for "from Order to merge" to work end to end); B. The Kernel only opens the PR and a person
   merges it (safer, but every Order needs a person's click, and the first version cannot run fully automatically).
   **Ruling: A.**
3. **The project's source of truth**: A. The project repository's target branch on GitHub (recommended: outside
   projects already take the repository as the truth, and people may push to it directly); B. Like SIA, a separate
   version store kept in the Kernel, with GitHub only a mirror (one more thing to keep in sync, and people's direct
   pushes would conflict). **Ruling: A.**
4. **Whether checks may use the network**: A. Allowed (recommended: npm/cargo cannot install dependencies without
   it; the risk is the one in section 4, that dependency scripts can send this project's code out); B. Not allowed:
   the project must commit its dependencies to the repository, or the Kernel installs them outside the sandbox
   first (safer, but the Kernel would have to run the package manager outside the sandbox, which means running
   untrusted install scripts outside the sandbox: worse). **Ruling: A, only through the 7890 proxy; the risk that
   dependency install scripts can send this project's code out stays in section 4.**
5. **New access for the rust toolchain**: A. Read-only access to `~/.cargo/bin` and `~/.rustup` (recommended: added
   only for projects registered as rust); B. The first version supports node only and adds no new access (node is
   enough for the front-end project). **Ruling: B.**
6. **Who changes the prompts for project Runs**: A. SIA changes the software development Line itself (recommended:
   the prompts are SIA's own part, and the Kernel only provides the `project` field); B. The Kernel adds a fixed
   note in front of the prompt (fast, but the Kernel would start writing words for the orchestration, against
   ADR-0012). **Ruling: A; the shape of the `project` field is fixed in section 2.**
