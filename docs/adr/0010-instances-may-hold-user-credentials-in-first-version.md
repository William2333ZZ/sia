# In the first version, instances can get the user's credentials; tightening waits until after launch

#11 found in a real test: once keychain reads are allowed so that Claude Code can log in, an instance can list the
keychain's entry names, and can very likely read other credentials such as the user's GitHub login (ADR-0006).
The decision maker's delegate planned to remove this allowance before real Claude Code went live (the user runs
`claude setup-token` once, #22), and to let instances act on GitHub only through the Kernel's narrow channel
(ADR-0009, #19).

After being told "它很可能也能拿到你的 GitHub 登录等其他凭证" ("it can very likely also get your GitHub login and other
credentials"), the user decided (2026-12-09, their words): "我觉得他们可以拿" ("I think they can have them"). Before
that, the user had also said about GitHub credentials: "你来直接给就行，你替我开，之后你让把开的凭证给他们" ("Just give it
directly, open it for me, then have the opened credential handed to them").

So, in the first version:

- Keychain reads stay allowed, and the user is not asked to run `setup-token`. #22 becomes a hardening item for
  after launch.
- Instances use this machine's logged-in `gh` and `git` directly (reading `~/.config/gh` is allowed for this), not
  through the Kernel's narrow channel. #19 becomes a hardening item for after launch. ADR-0009's design is kept
  and turned on then.
- Acceptance item 5b of spec #1 (the narrow channel refuses what is out of bounds) and the credential parts of 6a
  do not apply to the first version.

## Consequences (recorded as they are)

- The GitHub login instances hold can act on every repository of the user's account, not just `sia`. The only
  limits left are the instructions to instances (push only branches with the `sia/` prefix, never merge into the
  default branch, never touch other repositories) and the delivery record, which can be checked afterwards.
  Nothing enforces them.
- An instance can push straight to the default branch on GitHub and skip the Kernel's version checks. The version
  running on this machine is not affected: the Kernel's version store on this machine decides the current
  version, and the Kernel never pulls unchecked content from GitHub. This must stay so.
- Four things do not change: limits, stop, write isolation for the Kernel and for files outside the work
  directory plus read isolation for the rest of the user's home directory, and rollback when a change breaks
  things.

## The path to tightening

#22 (a dedicated login token, and the keychain allowance removed) -> #19 (the GitHub narrow channel) -> the user
makes a fine-grained token limited to the `sia` repository. SIA can propose and carry these out itself as
improvements after launch. The parts that change the Kernel go through a Kernel change request.
