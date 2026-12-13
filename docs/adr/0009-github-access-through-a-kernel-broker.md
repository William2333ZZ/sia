# Instances use GitHub through the Kernel's GitHub channel and get no credentials of their own

The "existing project" workflow (ADR-0008) depends on GitHub Issues (spec, locked Order, triage) and on branches
and PRs. The user let the delegate arrange GitHub access fully (their words:
"你来直接给就行，你替我开，之后你让把开的凭证给他们" ("Just give it directly, open it for me, then have the opened credential
handed to them")). The delegate decided: **open no new credential, and hand no credential to the instances**.
(2026-12-09, the delegate decided for the user; the recorder designed the mechanism.)

- **The GitHub channel is part of the Kernel.** It runs outside the sandbox, uses the existing login of this
  machine's `gh` (account William2333ZZ, credentials kept in the system keychain), and does GitHub operations for
  the instances.
- In the sandbox, instances cannot read credentials and cannot use `gh` or `git push` directly. The `gh` in an
  instance's PATH is a stand-in from the Kernel. It only sends structured requests to the channel, over the one
  local socket that is let through.
- The channel exposes only a small fixed set of operations, and they are hard-wired to work on William2333ZZ/sia
  only:
  - issues: view, list, create, comment, add and remove labels, close; set parent-child and blocking links for
    to-tickets;
  - push a non-default branch, only with the `sia/` prefix, never a force-push;
  - create a PR.
- Not exposed: merge into the default branch, delete branches, change repository settings, act on other
  repositories, any `gh api` call.
- The Kernel checks every argument one by one (number, label name, branch name, body). **It never puts a string
  from an instance straight into a command.** A body is passed only as data and is never interpreted or run.
- Every channel call is written to the delivery record, refused calls too.
- Only the Kernel pushes the default branch `master`, after it swaps in a new version.
- The Kernel's code and SIA's own part are in the same repository, with the Kernel in a protected directory. The
  channel refuses to push any commit that changes a Kernel path. No separate repository (the decision maker's
  reply).

The recorder added two points to the delegate's operation set, and the decision maker agreed:
1. Closing an issue is limited to issues SIA created. The body the decision maker wrote cannot be edited;
2. The number of issues created per round has a cap, and issues SIA creates get a source label automatically.

## Known weaknesses

1. **The existing login can do far more than this one repository.** Checked on 2026-12-09: its scopes are `gist`,
   `read:org`, `repo` and `workflow`, so it can act on every repository, Actions workflow and gist of the account.
   So this channel is only as safe as the Kernel code's checks are tight: once the checks have a hole, the whole
   account is exposed. Hardening (does not block the first version): the user makes a fine-grained token limited
   to William2333ZZ/sia with only issue and contents permissions, and it replaces the login the channel uses now.
2. **Leaking out through issues**: an instance can write what it can read into an issue body. The repository is
   private, and what an instance can read is already limited to its work directory.
3. **Spam and misleading issues**: eased by the cap and the source label.
4. **Prompt injection**: instances read issue content. Today only SIA and the decision maker write issues. Once
   outside issues or PRs are opened as a way in for requests, this has to be judged again.
5. **The socket**: the sandbox opens a gap for the channel's local socket. This needs a real test to confirm that
   the other read and write limits still hold once it is let through.
6. **No branch protection** (the decision maker's reply): turning it on means changing repository settings, and
   the channel does not expose pushing the default branch anyway. So the safety of the default branch `master`
   rests entirely on the channel's checks.

## Considered Options

- **Open a new credential and give it to the instances**: the user allowed it, but the delegate did not take it.
  Once an instance holds a credential, a leaked one can be used outside the sandbox. And fine-grained permissions
  cannot express "never push master" or "close only the issues you created".
- **Instances never touch GitHub, and the Kernel syncs afterwards**: the safest, but to-tickets needs the issue
  number at once to set blocking links, so the workflow cannot run.
