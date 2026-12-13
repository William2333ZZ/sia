# Each Run is a PR on GitHub, merged into a separate live branch, sia-live; the version store is still the truth

The user asked: "然后上线这种是不是 PR 合并那种？" ("So is going live the kind where a PR is merged?") and
"我觉得你可以以 codex 来启动 sia 来一起做提供 PR 了" ("I think you can start SIA with Codex and have it work with us
and provide PRs now"). The decision maker decided in a comment on locked Order #28 (2026-12-09):

- SIA's own version store is still what counts. A PR on GitHub is the outside mirror of each Run. When GitHub cannot
  be reached, work and version swaps go on; what was missed is sent once GitHub can be reached again.
- One branch and one PR per Run. When a Run passes review and enters the "queue before swap-in", the Kernel pushes
  the branch and opens the PR; the instance gets no push rights.
- The PR body is the change note. It names the issue it belongs to, and which program the implementer and the
  reviewer each are. The reviewer's verdict and the results of the two checks are posted as comments.
- Swapping in means the Kernel merges this PR, so the live branch and the current version match one to one. A PR that
  is not swapped in is closed, with the reason. When work is sent back to the implementer to redo, the same PR is
  updated.
- The live branch is a separate branch, not mixed with master. The builder decides how the two map.

This record writes down the builder's decisions. It replaces the item in #28's body that said "at the start, the
decision maker looks at each version and then merges it": now the Kernel merges directly. The code is in
`kernel/publish.py`.

## Three kinds of branch

| Branch | What it is | Who writes it |
|---|---|---|
| `master` | The source of the Kernel and the seed | Sessions outside SIA (the one that set SIA up, the decision maker's agent). Publishing never writes it; it only uses it as the starting point the first time it creates the live branch |
| `sia-live` | The mirror of the current version | Only the Kernel |
| `sia/<Run id>` | One Run's candidate; the PR's source branch, with `sia-live` as its target | Only the Kernel |

The branch names can be changed in the Kernel config: `"github": {..., "publish": {"branch": "sia-live", "prefix":
"sia/"}}`. Write `"publish": false` to turn publishing off. The live branch cannot be master or main.

Why not use master as the live branch: the Kernel code on master is kept and upgraded by sessions outside SIA, and the
seed's source is there too. Writing the current version back to master would mix it with that upkeep; when both sides
change the same file, no one can say which is right. ADR-0014 already settled that the truth for SIA's own part is the
version store, and the truth for the Kernel part is this copy of the Kernel code. With a separate live branch, each
truth stays clear.

## The tree of each commit

The tree of every commit on `sia-live` and `sia/…` is two parts put together:

- The files on the Kernel's list, taken from the Kernel code that is running SIA. When that is a git checkout, the
  files are the ones it tracks, and the content is what is actually running on disk (uncommitted changes in the
  checkout are published as they are).
- The files in the version's (or the candidate's) file tree that do not belong to the Kernel.

When the two are put together, every entry in the version's tree that falls on a Kernel path is dropped
(`publish._combine`), so publishing never overwrites a Kernel path.

There are only four kinds of commit on `sia-live`:

1. **Start publishing**: on the first publish, with master as its parent. The tree is the current version at that
   time.
2. **Kernel files aligned**: after a Kernel upgrade, when the Kernel files on the live branch differ from the running
   ones, they get a commit of their own. That way a PR holds only its own Run's changes.
3. **Merge PR**: the commit message is "第 N 版：……" ("Version N: ..."). The tree after the merge is version N.
4. **Roll back**: the commit message is "退回到第 M 版（原来运行第 N 版）" ("Rolled back to version M (was running
   version N)"). The tree is version M.

## What is published when

| What happens in the Kernel | On GitHub |
|---|---|
| A Run passes review and enters the queue before swap-in (`version_flow.drive`) | Push `sia/<Run>`, open the PR, post the reviewer's verdict (the code-review report) |
| The candidate's own checks pass | Comment "候选版本自带的检查：通过" ("The candidate's own checks: passed") |
| The self-change check passes | Comment "防砖化检查：通过" ("Self-change check: passed") |
| Another Run was swapped in first, and this one merges cleanly onto the new version | Update the same branch, with a comment saying so |
| Sent back to the implementer (merge conflict, checks failed after the merge, someone else's changes went missing) | Post the note given to the implementer as a comment; when the redone work enters the queue again, update the same branch and PR |
| Version N swapped in | First update the branch to version N's final form, then merge it into `sia-live` with a merge commit (`gh pr merge --merge --match-head-commit`) |
| Not swapped in (any refusal, an abandon, the redo after a send-back did not succeed, the changes are already all in the current version, the Kernel exited unexpectedly) | Close the PR, with a comment giving the reason |
| Refused before entering the queue (no change note, Kernel files touched) | No PR is opened; the failure is only in the delivery record |
| `sia rollback` | Add a "Roll back" commit on `sia-live`, and leave a comment on the PR of the version that was rolled back |

**Only add commits; never rewrite history, never force-push.** When a Run's branch is updated, the new commit's
parents are the branch's old head, plus the head of `sia-live` (if it is not already an ancestor). So the head of
`sia-live` is always an ancestor of the PR branch's head: the PR always merges, and the tree after the merge equals the
branch's tree, which equals the version swapped in.

## When GitHub cannot be reached

What is to be published is queued in `kernel/state/publish/outbox.json`, in the order it happened. The file tree of
that moment is first stored in the Kernel's own git repository, `kernel/state/publish/repo.git`. This step is local
only and needs no network, so it does not matter if the candidate is later deleted or changed by a merge.

The queue is sent in order. When an item cannot be sent, the queue stops at it, records the reason, and does not
retry by itself for 5 minutes. There are four times when the queue is sent again:

- when there is something new to publish;
- when a new Run starts;
- on a timer, while a parallel `sia serve` keeps running;
- `sia publish`, which sends at once and is not held by the 5 minutes.

The swap-in step holds the swap lock and only records what is to be sent. It goes to the network after it lets go of
the lock, so a slow GitHub does not hold up other Runs' swaps. When something is still unsent, `sia status` says so
(it also says so when the publish settings are wrong). No publish error holds up the Run: errors are only recorded as
events (`publish_error`, `publish_pending`).

If sending breaks off halfway, sending again does not open a second PR: the Kernel first looks for an existing PR by
branch name. Before it merges or closes a PR, it checks whether the PR is already merged or closed. A comment may be
posted twice, because when GitHub got it but the answer was lost, the Kernel cannot tell.

## Instances

The Workflow's `open_pr` request no longer opens a PR; it only records the title and description the implementer
wrote. When the Kernel opens the PR, the title is the implementer's, and the body is the change note, followed by the
implementer's description. Only the Kernel pushes, opens PRs, merges and closes.

## Considered Options

- **The live branch is master**: not taken, for the reasons above.
- **Merge as one squashed commit (squash), or rebase merge**: not taken. A merge commit keeps the PR branch's
  history, and the tree after the merge is sure to equal the branch's tree.
- **Open the PR only after swap-in**: not taken. The decision maker wants to see it on GitHub as soon as it enters
  the queue.
- **Force-push the branch so the PR has only one commit**: not taken. With commits only added, no record is lost, and
  no right to force-push is needed.
- **A separate, always-running publish process**: not taken. One queue, sent again at the times that already exist,
  is enough, and leaves no extra process to look after.

## Consequences

- Once the real home runs this Kernel, publishing starts even with nothing written in the config. The first publish
  creates `sia-live`, starting from master, with the current version of that time as its tree; after that, each Run
  gets a `sia/a-NNNN` branch and a PR. A test home that uses the real GitHub must change the branch names, for
  example to `sia-test-…`, or they will clash with the real Run ids.
- **Instances can in fact still push**: ADR-0010 lets instances hold the gh login in the first version (an instance's
  git gets its credentials from gh). So "the instance gets no push rights" today rests only on the Workflow not doing
  it; no sandbox guards it. A commit an instance pushes to `sia-live` is not wiped out by a force-push, but the next
  publish commit sets the tree back to the current version. To really take push rights away, the instances'
  credentials setup (`kernel/launcher.py`) must change, and ADR-0010 must be weighed again.
- When the Kernel is upgraded, `sia-live` gets one more "Kernel files aligned" commit.
- On the real GitHub, PRs and issues share one set of numbers; on the fake GitHub, PRs are numbered on their own from
  1001, so opening a PR does not shift the issue numbers.
- ADR-0009's "the default branch master is pushed only by the Kernel after it swaps in a new version" no longer
  holds: the Kernel never pushes master; what a swap-in updates is `sia-live`.
