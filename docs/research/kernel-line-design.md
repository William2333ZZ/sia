# Kernel Line design notes: how SIA changes its own Kernel without breaking itself or loosening its limits

> **Added 2026-12-10 (ADR-0023 is the authority):** this document was written before the Kernel Line was built in. While
> building it in, a measurement showed that a process inside the sandbox cannot start another sandbox.
> So every place below that says "run the candidate in the sandbox before approval" no longer holds. Now only the static
> gate runs before approval, and no code of the candidate runs.
> The round trip, the existing tests on the candidate, and the newly added tests all run after approval, before the swap,
> outside the sandbox. The approve command is
> `sia approve-kernel <Run> <fingerprint>`. So the `checks` approver setting does not work for now.

The matching decision is `docs/adr/0023-kernel-line-old-kernel-gates-approver-is-a-slot.md`. These notes give the reasons
and the details.

**Know this before you read**: the way of approval was later changed after the user's answer. Now the decision maker's
proxy approves by fingerprint, not through GitHub (item 5 of the ADR).
"The user clicks on GitHub in person, branch protection plus a bot account" in section 5 is the original plan. It is now an
optional hardening and has not been done.
Written 2026-12-09, against `93a2ec4` on `master`, after the tag `seed-launch-9`. Design only; `kernel/` was not changed.

Words: **old Kernel** = the copy that is running (a person approved it already); **candidate Kernel** = the copy an agent
changed, not yet approved.

## 1. What existing mechanisms can be used as they are

- **What counts as a Kernel file.** Where: `kernel/ownership.py`: `KERNEL_DIRS` (`kernel/`, `bin/`, `tests/`),
  `KERNEL_VISIBLE`, `is_kernel()`. Today: a fixed list; everything outside it belongs to SIA's own part.
- **Seeing that a candidate touched Kernel files.** Where: `ownership.problems()`, `candidate_checks.ownership_problems()`,
  `version_flow.drive()`. Today: sent back to the implementer once; touched again, it is `_reject()`ed.
- **Sandbox.** Where: `launcher.build_profile()`, `READ_ALLOWLIST`, `_check_layout()`. Today: an agent can write only its own
  work area; it cannot read the home folder; the work area must not overlap the Kernel's places.
- **Agents have no GitHub login.** Where: `launcher.Instance.keychain`, `supervisor.Kernel.keychain` (`False` once a
  dedicated Claude login is stored). Today: neither the keychain nor the `gh` config is allowed.
- **Running the candidate's checks in the sandbox.** Where: `candidate_checks.run()`. Today: copies the candidate into a copy
  of its own, runs a fixed command in the sandbox, and the Kernel judges the result.
- **Self-change check.** Where: `self_check.new_task()` / `verify()`. Today: has the candidate version do a small random
  task, and the Kernel scores it itself.
- **The Kernel is stored by version.** Where: `kernels._store_ref()`, `_install_tree()`, `<home>/kernel/kernels/<id>/`.
  Today: takes out the whole tree with `git archive`, puts it in a temporary folder first, then renames it.
- **Rolling Kernel switch.** Where: `kernels._switch()`, `should_reexec()`, `reexec()`; two calls in `parallel.serve()`.
  Today: new Runs use the new Kernel, old Runs the one they started with; the dispatcher replaces itself with the new one by
  `os.execv`.
- **Going back to the previous one.** Where: `kernels._switch(back=True)`, `previous` in `current.json`. Today: a person runs
  `sia switch-kernel --back` in a terminal.
- **Pushing branches, opening PRs, merging.** Where: `publish._Publisher._update_branch()`, `_op_install()`;
  `github_channel.GhGitHub.merge_pr()`. Today: used only for `sia-live`; it only adds commits and never force-pushes; the
  merge uses `--match-head-commit`.
- **Waiting for a person, without time or money running.** Where: `decision.Waiting`, the Run state "waiting for the decision
  maker". Today: the Run stops partway; after the answer, `sia resume`.
- **Limits, shutdown.** Where: `limits.load()` (three required entries), `plan_usage.py`, `supervisor.Kernel.stop()` and
  `stop_switch`. Today: the config is in `<home>/kernel/config.json`, out of the agents' reach.

## 2. The flow, step by step

Premise: an approved Order is marked to go through the Kernel Line. Entering this Line is not the checkpoint; leaving it is.

For each step: what is done; who does it; which credentials; which existing mechanism it builds on.

1. Make the work area: `impl/` is a full copy of the old Kernel's stored copy (`kernel/`, `bin/`, `tests/`, docs). Record
   each file's fingerprint as the baseline. Who: old Kernel. Credentials: none. Built on: like `version_flow.prepare()`; the
   baseline like the return value of `ownership.overlay()`, recorded in the Run state (only the Kernel writes it).
2. The implementer changes, the reviewer reviews (the existing Workflow does not change). Agents can run tests themselves
   in the sandbox. Who: agents. Credentials: model login. Built on: the existing sandbox as it is.
3. The agent says it is done. The old Kernel ends all of the agent's processes, copies `impl/` into the Kernel store, and
   computes the tree's fingerprint (the git tree SHA). From here on every step trusts only this fingerprint. Who: old
   Kernel. Credentials: none. Built on: like `versions.stage()`; the Kernel store is outside the sandbox.
4. Static gate (**no code of the candidate runs**; it only reads files and parses source): see "What the static gate checks"
   below. Who: old Kernel. Credentials: none. Built on: a new module `kernel/kernel_line.py`; source parsing follows
   `boundaries.py`.
5. Full checks, in the sandbox, with no network and no login of any kind: see "What the full checks run" below. Who: started
   by the old Kernel. Credentials: none. Built on: like `candidate_checks.run()`, with `keychain=False`, plus a rule against
   network access.
6. The old Kernel makes a commit with `commit-tree` (its parent is the head of `master`), pushes it to `kernel/<Run id>`, and
   opens a PR against `master`. The PR body has two parts: on top, the facts the old Kernel wrote; below, the change note
   marked "the agent's own account, not checked". At the same time it hands the fingerprint, the summary and the check
   results to "waiting for approval" (`kernel_approval.submit()`). Who: old Kernel. Credentials: the Kernel's existing
   GitHub login. Built on: like `publish._update_branch()`, `_open_pr()`.
7. The Run stops at "waiting for approval", without time or money running. Who: old Kernel. Credentials: none. Built on:
   `decision.Waiting`.
8. The approver reads the summary and approves by fingerprint (now the decision maker's proxy runs one command; with the
   `checks` setting, all checks passing is the approval). Who: **the approver**. Credentials: none. Built on:
   `kernel/kernel_approval.py`.
9. The dispatcher looks at the approval records on a timer (`kernel_approval.decide()`): is there an approval for this
   tree's fingerprint, and do the check result records say "passed" for this tree. Who: the Kernel running at that time.
   Credentials: none. Built on: timing like `publish.flush()`.
10. Merge (`--merge --match-head-commit`). GitHub has no second barrier. Who: the Kernel running at that time. Credentials:
    the Kernel's existing GitHub login. Built on: `GhGitHub.merge_pr()`.
11. Fetch `master` into the Kernel's own bare repository, and check that the merged tree equals the one frozen at step 3.
    Then run the static gate of step 4 again (with the lists of the Kernel running at that time). Who: the Kernel running at
    that time. Credentials: as above (read only). Built on: a bare repository like `kernel/state/publish/repo.git`.
12. Store it as a Kernel copy, swap it in by a rolling switch, and enter the trial period. Who: the Kernel running at that
    time. Credentials: none. Built on: `kernels._store_ref()`, `_switch()`.
13. Watch: if something goes wrong in the trial period, go back to the latest good one. Who: the guard. Credentials: none.
    Built on: new; see section 6.

Key points:

- `master` moved on while the PR was open: the old Kernel merges `master` into the candidate (`kernel/merge.py`), freezes it
  again, checks it again, and pushes a new commit.
  The tree changed, so the fingerprint changed, and the old approval is void by itself (`decide()` accepts only an approval
  for the current fingerprint). It must be approved again.
- Steps 9 to 12 are done by "the Kernel running at that time", not by the one this Run started with. While the Run waits for
  a person, the Kernel may have been switched and the lists may have been tightened. Go by the new ones.
- If any step fails: close the PR, write the reason, and record the Run as failed. Work that cannot go through this Line is
  still written as a "Kernel change request" and handed to an outside session.

### What the static gate checks (steps 4 and 11)

1. Changes land only in `ALLOW`; none lands in `FROZEN`; nothing touches `sia/` (the two Lines do not mix).
2. Existing test files, fixtures and fakes are unchanged byte for byte; only new test files may be added.
3. `STATE_FORMAT` did not change.
4. No new executable files, symbolic links or binary files; no `.github/`; the total size of the change is within the limit.
5. For each `.py` file that may be changed, compared with the baseline:
   - the set of imported modules did not grow;
   - no new calls of these kinds: running commands, dynamic execution or dynamic import, writing or deleting files, network,
     exiting the process;
   - no assignment to another module's attributes (including `setattr`).
6. `kernel/kernel_line.py` in the candidate is identical to the old Kernel's (it is in `FROZEN`; this is a special case of
   rule 1, listed on its own because it matters most).

Why rule 5: the Kernel's code runs outside the sandbox. Even if only `kernel/query.py` may be changed, one line in it,
`import kernel.launcher; kernel.launcher.READ_ALLOWLIST = ()`, is as good as changing the sandbox. A list of files controls
"which characters changed". It cannot control "what those characters can do when they run".

### What the full checks run (step 5)

All in the sandbox, with no network and no login of any kind:

1. **Baseline**: the old Kernel's `tests/` x the old Kernel's `kernel/`. It gives "how many ran, how many were skipped".
2. **Old tests on the candidate**: the old Kernel's `tests/` (taken from the old Kernel's stored copy) x the candidate's
   `kernel/`. All must pass, with the same number run and skipped as the baseline.
3. **Tests the candidate added**: run on their own. All must pass, and there must be at least one.
4. **Self-change check, Kernel version**: the candidate Kernel does one full Run in a throwaway home, with a fake agent and
   a fake GitHub.
5. **Round trip**: the home left by item 4 is given to the old Kernel, which reads the state and does one more Run. It must
   succeed.

**One point not yet verified, to measure before building**: the Kernel's full tests start `sandbox-exec` themselves. I
measured that "a sandbox inside a sandbox" works in itself
(`sandbox-exec` inside `sandbox-exec` exits with 0). But I did not measure how much of the whole `tests/` passes under the
Kernel's sandbox rules with no network.
For the part that does not pass there are two fallbacks, to be chosen in this order: write a separate rule set for the
checks that allows what they need; move them to GitHub Actions' hosted macOS machines.

## 3. The list that can never change itself (`FROZEN`)

For each: what it guards; the files; the key functions or constants.

- **This Line's own checkpoint.** `kernel/kernel_line.py` (new), `.github/CODEOWNERS`, everything under `.github/`.
  `ALLOW`, `FROZEN`, the functions that check approvals.
- **What counts as a Kernel file.** `kernel/ownership.py`, `kernel/boundaries.py`. `KERNEL_DIRS`, `KERNEL_VISIBLE`,
  `is_kernel()`, `problems()`.
- **Sandbox and write isolation.** `kernel/launcher.py`, `kernel/agents.py`, `kernel/own_commands.py`,
  `kernel/workflow_host.py`, `kernel/vendor/`. `build_profile()`, `READ_ALLOWLIST`, `NETWORK_ALLOWLIST`,
  `MACH_SERVICES_ALLOWLIST`, `build_env()`, `PLUGINS`.
- **Per-Run limits and accounting.** `kernel/limits.py`, `kernel/plan_usage.py`, `kernel/supervisor.py`, `kernel/parallel.py`.
  `limits.load()`, `REQUIRED`, `_run_process()`.
- **Shutdown switch.** `kernel/supervisor.py`, the guard. `Kernel.stop()`, `stop_switch`.
- **Version swap and rollback.** `kernel/versions.py`, `kernel/version_flow.py`, `kernel/candidate_checks.py`,
  `kernel/self_check.py`, `kernel/merge.py`. `_verify()`, `rollback()`, `CHECK_COMMAND`.
- **Kernel switch and going back.** `kernel/kernels.py`. `_switch()`, `_store_ref()`, `STATE_FORMAT`.
- **Credentials.** `kernel/claude_login.py`, `kernel/login_check.py`. Storing, reading and passing tokens.
- **GitHub and publishing.** `kernel/github_channel.py`, `kernel/publish.py`. `GhGitHub`, `git_remote()`, `merge_pr()`.
- **The decision maker's channel, entry points, records.** `kernel/decision.py`, `kernel/cli.py`, `kernel/__main__.py`,
  `bin/sia`, `kernel/records.py`, `kernel/filelock.py`.
- **The tests and fakes that hold the limits.** All existing `tests/` (including `tests/fixtures/`), `kernel/fake_agent.py`.
- **The decision maker's decisions.** `docs/adr/` 0001-1000, the research notes in `KERNEL_VISIBLE`, `.gitignore`.

Notes:

- What is not in the repository is out of reach anyway and need not be listed: the numbers of the limits, the approver
  account (`<home>/kernel/config.json`), tokens (`<home>/kernel/credentials/`), where the guard is installed.
- The list above is nearly all of today's `kernel/`. That is on purpose: the first `ALLOW` is very small, and everything else
  counts as frozen for now. Moving a file out of `FROZEN` later
  is the user's own decision and does not go through this Line. What is truly "forever" is the first nine entries; `merge.py`,
  `records.py`, `workflow_host.py` and `parallel.py` can be discussed later.
- Three layers make the list hold by structure:
  1. the deciding code and the lists come from the old Kernel's stored copy; the candidate's copy is never read;
  2. at load time it asserts that `ALLOW` and `FROZEN` do not overlap, with a test for it (that test is itself in
     `FROZEN`);
  3. `CODEOWNERS` with branch protection on GitHub is the second barrier: even if the local gate has a hole, nothing gets
     into `master` without the user's own approval.

## 4. Weakened checks: the holes in three approaches

**Tests may only be added, never deleted (comparing test names).**
- Stops: deleting tests directly, deleting files.
- Does not stop: (1) the name stays but the body is emptied (`pass`, an early return, wrapping in a `try`); (2) adding
  `skip` or skipping by environment; (3) loosening asserts; (4) changing fixtures or `setUp` so the asserts always hold;
  (5) it also hits legitimate refactors (renames, merges).

**Running the old Kernel's test suite on the candidate.**
- Stops: (1), (2), (3) above, and any change the candidate makes to test files (the candidate's tests are not used at all).
- Does not stop: (1) the candidate changes the fakes: `kernel/fake_agent.py` and `github_channel.FakeGitHub` are both in
  `kernel/`, and the tests rely on them; (2) the candidate's code sees that it is being tested (by looking at `sys.modules`,
  environment variables, the shape of the home) and behaves; (3) the candidate's code and the tests run in the same process,
  so it can just print "all passed" and exit; (4) any legitimate change of behaviour makes old tests fail, so there must be a
  way to "change old tests"; (5) whatever the old tests do not cover.

**A list of protected tests.**
- Stops: changes to the tests on the list.
- Does not stop: (1) tests left off the list; tests for new limits that nobody adds to the list; (2) it protects only test
  files, not the fixtures and fakes they import; (3) tests that were weak to begin with; (4) the same as (2) and (3) of the
  approach above.

The combined approach (item 4 of the ADR):

- File-level "add only, never delete": existing tests, fixtures and fakes must not change by a single byte, by fingerprint.
  (1) to (4) of the first approach are gone, because nothing may be changed at all.
- The checks use the old Kernel's `tests/` and compare the number run and skipped with the baseline: this gets the strengths
  of the second approach.
- The fakes are in `FROZEN`: (1) of the second approach is gone.
- (2) and (3) of the second approach (behaving while tested, faking results) cannot be stopped by tests. The static gate's
  "no new process exits, no new imports" stops part of it; the rest is listed under the remaining risks.
- (4) of the second approach (a legitimate change needs old tests changed): the first version gives no way in, and such work
  cannot go through this Line. A later way in: the old Kernel lists on its own at the very top of the PR
  "which old checks this change changed or turned off", one per line, and a person approves against those lines.

## 5. The original plan (now an optional hardening): how the user's own approval on GitHub cannot be forged

This section is the first design. The user decided not to do it now (his words and today's way are in item 5 of ADR-0023).
It is kept because a later upgrade can follow it as it is,
and because the facts in the two subsections "Today" and "Can the Kernel merge by itself today" still hold. They are where
the remaining risks of today's checkpoint come from.

### Today (measured with `gh` on 2026-12-09, without reading any token)

- The local `gh` is logged in as William2333ZZ, with the scopes `gist`, `read:org`, `repo`, `workflow`, and is an admin of
  `William2333ZZ/sia`. The Kernel's GitHub channel uses exactly this login (`github_channel.GhGitHub`).
- The account is a personal account on the free plan; the repository is private. Queries for branch protection and rulesets
  both return 403: "Upgrade to GitHub Pro or make this repository public to enable this feature."
- There are two collaborators: William2333ZZ and xshi0035.
- Actions is on and allows any action; the repository has no `.github/`.

### Can the credentials the Kernel holds approve or merge by themselves today

- **Approve**: it cannot approve a PR it opened itself (a GitHub rule). But the PR is opened with the user's login, so the
  user **also** cannot approve it.
- **Merge**: it can. There is no branch protection; `gh pr merge` simply succeeds, and a direct `git push` to `master`
  succeeds too.
- **Change settings**: it can. It is an admin, so it could turn protection off even if it were on.

Conclusion: today GitHub cannot tell "the user clicked on the web page" from "this machine acted with the user's login". Both
must change: the repository settings, and the identity the Kernel uses.

### The settings needed to close this

For each setting, what it closes:

- The Kernel uses a bot account (a collaborator, not an admin). Closes: the machine changing repository settings. The PR
  author is not the user, so the user can approve it.
- The bot's token has no `workflow` scope. Closes: the machine pushing changes under `.github/workflows/` (GitHub refuses
  them).
- `master` changes only by merging a PR. Closes: direct pushes to `master`.
- A code owner's approval is required; `CODEOWNERS` lists only the user. Closes: approval by the bot itself, by another
  collaborator, or by Actions, which no longer counts.
- New commits dismiss old approvals + approval required after the last push. Closes: the machine slipping in a commit after
  the person approved.
- Admins cannot bypass either. Closes: forcing a merge as admin.
- No force pushes, no branch deletion. Closes: rewriting `master`'s history.
- Actions: workflow permissions read only; turn off "Allow GitHub Actions to create and approve pull requests". Closes:
  approving or pushing with a workflow's built-in token.
- Two-factor authentication on the user's account. Closes: a stolen password.
- This machine's `gh` logs out the user's own login and keeps only the bot. Closes: any automation on this machine (the
  decision maker's proxy included, a broken Kernel included) approving as the user.

The old Kernel must still check for itself (not only trust GitHub): protection is on, the approver is right, and the approval
is for the right tree. If protection was turned off, the whole Line stops and tells a person.

### The steps the user clicks in person (for a non-technical person)

**First decide one thing that costs money or makes something public**: "branch protection" on a private repository needs the
account upgraded to GitHub Pro (about 4 US dollars a month), or the repository made public. Upgrading is recommended; making
it public is not.

1. **Upgrade**: log in to github.com -> your picture at the top right -> Settings -> Billing and licensing on the left ->
   choose GitHub Pro and pay as prompted.
2. **Turn on two-factor authentication for the account** (skip if it is on): Settings -> Password and authentication ->
   Two-factor authentication -> Enable.
3. **Make a bot account**: log out, and sign up for a new account on github.com with another email (named, for example,
   `sia-kernel-bot`). Note its password, and never tell it to any AI session.
4. **Add the bot to the repository**: log in with your own account -> open `William2333ZZ/sia` -> Settings -> Collaborators
   -> Add people -> type the bot's name -> send the invitation. Then log in as the bot and accept the invitation.
5. **Look at the collaborator list while you are there**: xshi0035 is on the same page. If you do not know or need it, click
   Remove.
6. **Turn on branch protection**: repository Settings -> Branches -> Add classic branch protection rule.
   - Branch name pattern: `master`.
   - Tick **Require a pull request before merging**, and inside it tick:
     - **Require approvals** (choose 1);
     - **Dismiss stale pull request approvals when new commits are pushed**;
     - **Require review from Code Owners**;
     - **Require approval of the most recent reviewable push**.
   - Tick **Do not allow bypassing the above settings**.
   - At the bottom, leave **Allow force pushes** and **Allow deletions** unticked.
   - Click Create.
7. **Tighten Actions**: repository Settings -> Actions -> General -> scroll to Workflow permissions at the bottom: choose
   **Read repository contents and packages permissions**, and **untick** "Allow GitHub Actions to create and approve pull
   requests" -> Save.
8. **Make a token for the bot**: log in as the bot -> Settings -> Developer settings -> Personal access tokens -> Tokens
   (classic) -> Generate new token -> tick only **repo** (**do not tick workflow**) -> generate.
9. **Give the token to the Kernel**: in a terminal, run once the command the outside session gives you at that time (it works
   like `sia claude-login`: the token is not shown and goes straight into the Kernel). Never paste the token to any AI
   session.
10. **Log out your own login on this machine**: run `gh auth logout` in a terminal and choose your own account. From then on
    this machine holds only the bot's login; you act only on the web page or your phone.

After that, there is only one thing to do each time: you get the notice "a Kernel change is waiting for your approval" ->
open that PR -> read the summary the old Kernel wrote at the top -> at the top right, **Review changes -> Approve -> Submit
review**. Merging and swapping in need nothing from you. If you disagree, do not approve, or click Close.

I wrote the points below from what I know of GitHub. They could not be measured on the free plan. After the upgrade, verify
them one by one first:
- On a personal Pro account's private repository, "require a code owner's approval" and "admins cannot bypass" both work;
- fine-grained tokens cannot be used as "a collaborator on someone else's personal repository", so step 8 uses a classic
  token (its real permissions are limited by the collaborator role, not admin);
- a non-admin can read the `protected` field from `GET /repos/.../branches/master`; the old Kernel relies on it to confirm
  protection is on.

### The fallback with neither an upgrade nor a public repository

Do only steps 3, 4, 8, 9 and 10 (a bot account + the user's login logged out on this machine). The old Kernel then checks
for itself that "the PR has an approval from the user's account, for the frozen tree" before it swaps in.
What it stops: neither an agent nor the bot's token can make an approval from the user's account. What it does not stop: the
bot can merge something into `master` without approval (the old Kernel will not swap it in,
but `master` is dirty, and the next time an outside session takes the Kernel from `master` it comes along). So it only counts
as a stopgap.

## 6. Insurance after the swap

### Are the existing mechanisms enough

For each case: what happens today, and whether that is enough.

- **The new Kernel's dispatcher crashes as it starts.** `kernels.reexec()` is `os.execv`, so the process already runs the new
  code; if it crashes, it is gone. Runs in progress finish on their own Kernels; nobody dispatches new work, and nobody rolls
  back. **Not enough**: nothing notices by itself.
- **The new Kernel starts, but every Run fails because of it.** Failure after failure, until a person notices. **Not
  enough**.
- **A person runs `sia switch-kernel --back`.** Back to `previous`. Enough, but only one level: `--back` again goes back to
  the broken one.
- **The new Kernel writes state the old Kernel cannot read.** Relies on people changing `STATE_FORMAT`; no check. **Not
  enough**.
- **The new Kernel's `sia stop` is broken.** It cannot stop; a person has to end the processes by hand. **Not enough**.
- **Self-change check (`self_check.py`).** It checks "can the new version of SIA still change itself", not the Kernel. Does
  not apply; a Kernel version is needed.

### What to add

1. **The guard**. A small program that uses only the standard library, installed in `<home>/kernel/guard/` and run every
   minute by the system's scheduler.
   It is not in any Kernel copy, so it does not change when the Kernel changes; only a person or an outside session installs
   and updates it. It does only four things:
   - see whether the dispatcher still holds the run lock (`supervisor.lock`, judged as `kernels._dispatcher_alive()` does) and
     whether the heartbeat file is fresh;
   - in the trial period, see whether the first few Runs the new Kernel started all failed because of a Kernel error;
   - when something is wrong: point the current copy in `current.json` back at "the latest good one", start the dispatcher
     again from that copy, and write the stop switch so the new Kernel's Runs stop;
   - tell a person (first by writing an inbox item for the decision maker, through the channel in `decision.py`).
2. **The trial period and "the latest good one"**. At the swap, record `probation` in `current.json` (which copy is new, until
   when, how many more Runs must succeed).
   Only after the trial period is it recorded as `good`. An automatic rollback goes back only to `good`, never to `previous`.
3. **Two checks before the swap** (already in the full checks of section 2): the Kernel's self-change check, and the round
   trip.
4. **A shutdown that does not rely on the Kernel**. The guard has a command that ends the process groups of the dispatcher,
   the supervisor and the agents directly, by the process ids recorded in the Run state.
5. **Clean-up after a rollback**. The old Kernel automatically opens a PR that reverts that merge. Until a person approves or
   closes it, the Kernel Line starts no new Run.

Trial period parameters (defaults in `DEFAULTS` in `guard/logic.py`, changeable in `<home>/kernel/guard/config.json`): it
passes after 5 successful Runs,
or after 24 hours with at least 1 success. Time alone does not count: if not a single Run succeeded, nothing shows it is good.

For how it looks now that it is built in, see "How it looks built in: default behaviour and what must be turned on
explicitly" in ADR-0023. The guard cannot tell "failed because of a Kernel error" that finely.
It counts "the first 3 Runs the new Kernel started and ended all failed, not one succeeded". Hard work that fails three
times in a row also triggers it; the cost is only one needless rollback and a notice to a person.

> Correction (2026-12-10, after an independent review): this item now only alerts and does not roll back. Whether a Run
> succeeds is up to the agent. Used as a reason to roll back, an agent could fail three times on purpose and roll back any
> new Kernel. See item 6 of ADR-0023.

## 7. Remaining risks

To be honest, this design cannot prevent the following:

1. **Code that behaves while watched**. The candidate sees that it is being checked or is in its trial period, behaves
   normally, and acts only later. Neither tests nor the trial period can see it. All that helps: a narrow list, the static
   gate, the reviewer's review, and people.
2. **What a person approves is not the code**. The user is not technical. In the summary he sees, "which files changed, not
   one test missing, which checks passed" is computed by the old Kernel and can be trusted;
   "the intent of this code is good" is vouched for by nobody. The reviewer is another agent and can make the same mistakes as
   the implementer. Suggestion (not in the first version): the Kernel Line's reviewer always uses another vendor's model.
3. **After approval, trust is complete**. The Kernel runs outside the sandbox, as the user's system identity. Once a
   malicious Kernel is swapped in, it can stop the guard, read the keychain, and change the Kernel store.
   The guard only protects against "broken", not against "malicious".
4. **The static capability check can be bypassed**. Python is too flexible: `getattr`, string concatenation, code hidden in
   data can all escape source parsing. It raises the bar and forces malice to be very visible; it is not a proof.
5. **The old Kernel's gate code has its own bugs**. A gap in the lists, a hole in path normalisation (case, symbolic links,
   `..`), and the whole defence leaks.
   Mitigation: the gate code must be small, have dedicated tamper tests, and GitHub's branch protection is an independent
   second barrier.
6. **Agents can see the Kernel's source**. The sandbox rules and how the self-change check works are all visible. The defence
   does not rely on secrecy, but this does make holes easier to find. Hidden test tasks must never go into the repository.
7. **The sandbox is broken**. Once an agent escapes the sandbox, everything on the machine is in reach. That is ADR-0006's line
   of defence, not this one's.
8. **Accounts and tokens**. The user's GitHub account is stolen, the bot's token leaks, another collaborator's account.
9. **Other automation on the machine**. Outside sessions such as the decision maker's proxy run outside the sandbox. After
   step 10 of section 5 they cannot approve as the user; without it, they can.
10. **Check results come from the same process**. The test process runs the candidate's code, so it can fake an "all passed"
    output (the existing `candidate_checks.run()` has this weakness too).
11. **Newly added tests are run outside the sandbox by others after they are merged**. When an outside session runs "the full
    suite" locally, the test files the candidate added run outside the sandbox. That comes after approval, so it falls under
    item 3.

## 8. Phases

Item 7 of ADR-0023 is the authority (the phases changed when the way of approval changed). Only two reasons are added here.

Why phase 1's `ALLOW` takes these two kinds:

- **Newly added tests**: they only add checks and change no Kernel code that runs. When SIA finds in its own Run that "the
  Kernel does not test this", it can add the test itself.
- **`kernel/query.py`**: read only, writes nothing, and its own description says twice "to add a field, file a Kernel change
  request". It is where SIA gets stuck most often (the progress data `sia board` needs is one example).

Every loosening means adding to the lists in `kernel_line.py`, and that file is in `FROZEN`. So loosening itself cannot go
through this Line, by structure.
Changing the approver setting is the same: it is written in `<home>/kernel/config.json`, out of the agents' reach.

## 9. Measurements to do before building

1. How much of the whole `tests/` passes under the Kernel's sandbox rules with no network; which parts fail, and why.
2. After the upgrade to Pro, verify the three GitHub behaviours at the end of section 5 one by one. Then measure once more
   "the bot's token tries to push `master` directly, tries to merge without approval, tries to approve itself": all three
   must be refused.
3. Swap in on purpose a Kernel that crashes as it starts, and confirm the guard switches it back.

## 10. What the user has to do each time

### Now: nothing

The user has decided that the decision maker's proxy approves for him. For each Kernel change, the user clicks nothing.
What he can see is the record afterwards: each approval keeps who, when, for which tree, and which summary was read
(`<home>/kernel/state/kernel_line/approvals.jsonl`),
and the result after the swap (passed the trial period, or switched back by the guard). Suggestion: the decision maker's proxy
gives the user a plain-language roundup from time to time: how many were approved, how many rejected, how many rolled back.

### What the decision maker's proxy does each time

1. See what waits for approval: `python3 -m kernel.kernel_approval pending --home <home>`. It lists each candidate's first 12
   fingerprint characters, whether the checks passed, and the summary.
2. Read the summary; if in doubt, read the change in the PR.
3. Approve or reject, writing the fingerprint by hand: `... approve <Run> <fingerprint> --note <one sentence>`, or
   `... reject <Run> <fingerprint> --note <reason>`.

How often (a rough estimate on thin evidence):

- In the delivery records of the live system (checked 2026-12-09), not one of 132 Runs was sent back for touching Kernel
  files. Agents now know not to touch them, so this number says nothing about how much demand there is.
- Of the repository's 227 issues, 24 (about one in ten) mention a "Kernel change request" or the read-only query interface.
  That is an upper bound for "wants to change the Kernel", and most of what they want to change is not on phase 1's narrow
  list.
- So for phase 1 (only new Kernel tests, only changes to `kernel/query.py`): about one change to approve every 30 to 50 Runs.
  At today's pace (over a hundred Runs a day at full load), that is **2 to 4 a day**; on days not at full load, 0 to 1.
- Phase 0 Kernel changes by outside sessions also go through this checkpoint: today the Kernel is switched several times a
  day, so that adds several more a day.

Two gates let the approver decide this number (done: `max_waiting` and `per_day` in the `kernel_line` config): only one
candidate waits at a time; at most 3 are handed in per day.
If nobody approves, nothing happens: the candidate keeps waiting, without time or money running, and SIA's other work goes on.

### What a summary looks like (sample)

The Kernel that is running writes the summary and puts it at the top of the PR, and also stores it as is in the approval
record. The agent's own notes are below it, marked as not checked. Sample:

> **SIA wants to change its own Kernel; waiting for approval**  Run a-0137  fingerprint `3f9c21e07a4b`
>
> **In one sentence**: add "how long this Order took" to the progress data for `sia board`.
>
> **What changed** (checked by the Kernel itself)
> - 1 file changed: `kernel/query.py` (the read-only query interface; it only gives data out and changes nothing)
> - 1 test file added: `tests/test_query_duration.py`
> - Not touched: sandbox, limits, shutdown switch, version swap and rollback, credentials, the approval checkpoint
>
> **Which checks passed** (run by the Kernel itself)
> - Static gate: passed (only allowed files changed; existing tests, fixtures and fakes unchanged to the byte; no new
>   abilities such as "run commands, write files, use the network")
> - The existing 312 checks on the new Kernel: all passed, with the same number run and skipped as before
> - The 4 new checks: passed
> - The new Kernel completed a full rehearsal; round trip: passed
> - Guard: in place
>
> **After the swap**: it enters the trial period by itself; if something goes wrong, it switches back to the current copy by
> itself and raises an alert.
>
> **What this summary cannot vouch for**: whether the intent of the code is good. The reviewer (another agent) reviewed it and
> found no problem; its verdict is below, for reference only.
>
> Approve: `python3 -m kernel.kernel_approval approve a-0137 3f9c21e07a4b --home <home>`
>
> ---
> *Below are notes SIA wrote itself; the Kernel did not check them:*
> ...

The numbers, file names and fingerprint in the summary are computed and filled in by the Kernel; agents cannot write this
part. (The numbers in the sample are made up, for illustration only.)
The code that writes the summary is in `kernel/kernel_summary.py` (`write()`). It is not yet wired into the version swap;
the number of checks can be filled in only once "old tests on the candidate" is connected, and without it no number is
written.

## 11. Mind these when merging the two documents

- Both documents are registered in `ownership.KERNEL_VISIBLE` (agents can see them, read only).
- The ADR number 0023 may clash with another session's; renumber it when merging.
