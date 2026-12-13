# ADR-0036: Only what trusted accounts wrote on GitHub counts, decided where GitHub data comes in

Status: proposed (2026-12-13). Code: `kernel/github_channel.py` (`trusted_view`, `trusts`, `allowlist`, the
`GhGitHub` and `FakeGitHub` reads), `kernel/project_tree.py` (`channel`), `kernel/desks.py` (`why_not_writable`,
`keychain_exposed`), `kernel/order_queue.py` (`take_next`, `_over`), `kernel/config.py` (`startable`),
`kernel/order_ops.py` (`approve`'s message). Tests: `tests/test_trusted_authors.py`, and the ratchet
`GitHubThroughTheChannel` in `tests/test_boundaries.py`. Amends ADR-0010 (the Kernel uses the logged-in gh),
ADR-0027 (desks) and ADR-0032 rule 3 (the keeper judges person-filed Orders).

## Context

The SIA repository is about to become public. On a public repository any GitHub account can open an issue,
comment on any issue or pull request, and open a pull request from a fork. The Kernel was written for a private
repository and took everything there as the owner's:

- The keeper in `orders: act` approved "person-filed" Orders: every open issue without an approval record or a
  Run-made label (ADR-0032 rule 3). A stranger's issue was such an Order. Measured on this change's base: a
  stranger's issue was handed to the keeper, approved and run by the fake-agent harness.
- `sia approve N` approved whatever issue N was.
- Picking hands the comments on held follow-ups to its Run (`followups.md`); anyone could comment there.
- Triage and the keeper get the open issues' titles and bodies; the goal repository's text goes to picking.
- `find_pr(branch)` asked `gh pr list --head branch`, which also matches a fork's branch of the same name.
- `desks.Desk.why_not_writable` skipped the private-repository check for SIA's own queue: it assumed private.

Labels and blocked-by links need triage access, and only the author and collaborators can edit an issue's body.
Approval locks the title and body (`desks.lock_problem` refuses a Run whose issue changed after approval). None
of that stops a stranger's own issue, or their comments.

## Decision

1. **Who counts.** On a repository, the account that owns it (the part of `owner/repo` before the slash) and the
   logins in `github.trusted_authors` of the Kernel config (default: none). Logins compare without case. The
   login is the one GitHub's API reports as the author, never text in a body or title. No login (gh left the
   field out, a deleted account) is not trusted. A bad `trusted_authors` (not a list of GitHub logins) is a
   ConfigError: the channel does not start.
2. **Decided at the one door.** `kernel/github_channel.py` is the only Kernel code that reads GitHub (ADR-0027
   already makes every channel come from a desk). Its reads drop what is not trusted, so no caller can forget:
   - `get_issue` is None, and `list_issues` leaves the issue out, unless a trusted account opened it;
   - comments by anyone else are dropped, and `comment_authors` stays paired with what is left;
   - `find_pr` names only a pull request from this repository's own branch (`isCrossRepository` false) opened by
     a trusted account;
   - `get_pr` no longer fetches comments: nothing used them.
   - `list_issues` asks GitHub for each trusted login's issues on its own (`gh issue list --author`), so no number
     of issues anyone else opens can push a trusted account's out of the list; what comes back is still checked by
     its author (GitHub answers `--author` for a login that does not exist with issues apps opened). A listing
     that reaches `LIST_LIMIT` (1000) may be cut off and is a ConfigError, never a shorter list. Its cost grows
     with trusted accounts' issues only.
   - `gh issue list` carries only an issue's first 100 comments, the oldest, so a stranger's hundred comments
     could hide the owner's newer answer. An issue listed with 100 comments is read again with `gh issue view`,
     which reads them all. If that read fails (its cap is the 60-second gh timeout) the trusted comments already
     read stay and the issue is marked `comments_incomplete`; picking's `followups.md` and `owner.md` say so.
   This applies to every desk: SIA's queue, each project's own queue and the goal repository. Picking's own
   "only the owner's words" rule for the goal repository (ADR-0024 appendix) stays on top of it.
3. **What follows.** An untrusted issue is never queued, never handed to the keeper, triage or picking, and never
   approved: every approval path goes through `order_ops.approve_and_lock`, which reads the issue through the
   channel. An untrusted comment never reaches a prompt. A fork's pull request is never fetched, edited or
   merged; the Kernel fetches only `refs/heads/` of the base branch, which only collaborators can push.
   An approval is withdrawn only on what GitHub says about that issue itself (`order_queue._over`: `get_issue`
   finds it closed, or finds no issue a trusted account opened). An issue missing from a listing, a listing that
   failed, and a `get_issue` that failed all leave the approval where it is.
4. **No per-issue override.** `sia approve` on a stranger's issue refuses and says how to go on: the owner opens
   an issue of their own with the text they accept, or adds the account to `trusted_authors` (a config edit,
   which trusts all that account writes from then on). A per-issue override would read untrusted text between
   the operator looking and the command running (the author can edit it in between), and an owner-filed copy
   made by the Kernel would be open to the keeper's approval before the operator read it.
5. **SIA's own repository may be public, when the config says so.** `why_not_writable` now asks GitHub about
   SIA's repository too (cached for a minute, like a project's). Private: as before. Public: allowed only when
   `"github": {"public": true}` is set; otherwise nothing new is approved and the reason says to set it. A
   project's repository must still be private, as before.
6. **The local queue** (`"kind": "local"`, ADR-0030) is not filtered: only `sia order add` on that machine writes
   it. The fake GitHub writes as `FakeGitHub.LOGIN` unless a test says otherwise (`act_as`), and that login is
   trusted on every fake repository, as the live gh login is on the owner's.
7. **Ratchets.** `tests/test_boundaries.py` `GitHubThroughTheChannel` (run on every Kernel candidate) fails when
   a file in `kernel/`, `guard/` or `bin/` other than the channel builds a gh command, uses `GH_BIN` or names
   GitHub's API, and when a gh read in `GhGitHub` is added or changed without being pinned in `GH_READS`.
   `tests/test_trusted_authors.py` `RealChannel` calls every pinned read against a fake gh whose every answer
   carries untrusted text. The scans catch honest mistakes, a gh call written the plain way in the wrong file.
   They do not stop code written to get past them (a command name built from pieces, a call through a variable).
   The core review of each Kernel change has to catch that.
8. **No keychain login next to a public repository.** Without SIA's own Claude Code token the instances read the
   keychain, and with it the owner's whole gh login (ADR-0010). `config.startable` (checked before every Run,
   resume, keeper round and triage call) refuses while that is so and SIA's repository is public or has
   `github.public: true` (`desks.keychain_exposed`). The message says how to store the token. While GitHub does
   not answer, only `github.public` decides, so an outage still does not stop work (ADR-0021); that is why
   setting it is part of making the repository public.
9. **Identity is the login, not pinned to an account id.** gh reports an issue author's and a pull request
   author's node id, but a comment author's login only. Pinning ids for issue authors alone would leave comments
   open to a reused login, and needs a state file per channel. It is left out: if a trusted account is renamed
   or deleted, remove its old login from `trusted_authors` (or, for the owner, update `github.repo`) at once,
   because someone else can register the freed login.

## Consequences

- If the Kernel's gh login is not the repository's owner, the Kernel's own issues (follow-ups, picking's
  questions) are untrusted until that login is in `trusted_authors`. Today the gh login is the owner on all four
  repositories, and every existing issue and comment there was written by it (read on 2026-12-13).
- A repository owned by an organisation trusts nobody but `trusted_authors`: the organisation is not a login.
- A trusted Order blocked by an untrusted issue stays blocked (the blocker reads as missing).
- The Kernel no longer reports how many strangers wrote in the goal repository; it never sees them.
- This version cannot pass the old Kernel's round-trip check (`kernel/roundtrip_check.py` from before it writes
  fake issues with no author, which this version does not trust). It is installed by the operator, not through
  the Kernel Line; later candidates are checked by this version's round trip.
- Not covered here, outside the Kernel's reach: an agent in its sandbox has network access and can read the public
  repository's issues and comments itself (as it can read any web page); instances have no GitHub login only
  while the Kernel holds Claude Code's own token (`keychain` false, #22). Repository settings decide who may open
  issues, whether fork pull requests run workflows, and what Actions may do.
- **Known, mitigated, not closed: laundering through an agent.** An agent can read a stranger's public text (for
  example a comment, over the network) and write it into a follow-up or another Kernel-filed issue. That issue
  is then the Kernel's own, so it is trusted. What stands in the way: the interaction limit below (strangers
  cannot write on the repository at all), and the screen every Run-made Order passes before it can be approved
  (`order_drafts`, and the categories that only a person may approve). The channel cannot tell a laundered
  sentence from the agent's own.

## Settings at flip time

Before the repository is made public, and kept while it is:

1. **Interaction limits: collaborators only** (repository settings, "Interaction limits"; it lapses after at most
   six months, so renew it). Strangers then cannot open issues, comment or open pull requests. The channel's
   filter is the second line, not the only one.
2. **Actions off** for the repository, so that no workflow runs on a fork's pull request or with the repository's
   token.
3. **SIA's own Claude Code token installed** (`sia claude-login`, #22), so instances never hold the owner's gh
   login. Rule 8 refuses to start Runs otherwise.
4. **`"github": {"public": true}`** in the Kernel config, so the Kernel keeps writing to its queue (rule 5).
