# ADR-0036: Only what trusted accounts wrote on GitHub counts, decided where GitHub data comes in

Status: proposed (2026-12-13). Code: `kernel/github_channel.py` (`trusted_view`, `trusts`, `allowlist`, the
`GhGitHub` and `FakeGitHub` reads), `kernel/project_tree.py` (`channel`), `kernel/desks.py` (`why_not_writable`),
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
   This applies to every desk: SIA's queue, each project's own queue and the goal repository. Picking's own
   "only the owner's words" rule for the goal repository (ADR-0024 appendix) stays on top of it.
3. **What follows.** An untrusted issue is never queued, never handed to the keeper, triage or picking, and never
   approved: every approval path goes through `order_ops.approve_and_lock`, which reads the issue through the
   channel. An untrusted comment never reaches a prompt. A fork's pull request is never fetched, edited or
   merged; the Kernel fetches only `refs/heads/` of the base branch, which only collaborators can push.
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
   a Kernel file other than the channel builds a gh command, uses `GH_BIN` or names GitHub's API, and when a gh
   read in `GhGitHub` is added or changed without being pinned in `GH_READS`. `tests/test_trusted_authors.py`
   `RealChannel` calls every pinned read against a fake gh whose every answer carries untrusted text.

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
