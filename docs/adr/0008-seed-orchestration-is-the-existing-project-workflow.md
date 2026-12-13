# The seed's Workflow is mattpocock-skills' "existing project" workflow

The user defined the first version's outcome (their own words): "你现在启动的是claude code，之后你启动 sia" ("what you
are starting now is claude code; after that, you start sia");
"启动sia里面的有两个claude code 他们有 mattpocock-skill，然后按照 已有项目继续迭代" ("inside the started sia there
are two claude code, they have mattpocock-skill, and then they keep iterating as an existing project");
"你来代替我来决策不断实现sia这这最终目标" ("you make the decisions in my place and keep working toward sia's final goal"). So we no longer draft the seed's
Workflow ourselves. It uses the "existing project" workflow of Matt Pocock's skills:

- new feature: grill-with-docs -> (small) implement, or (large) to-spec -> to-tickets -> implement;
- clear small change: tdd -> code-review;
- hard fault: diagnosing-bugs -> fix -> retro;
- outside feedback: triage -> implement;
- opening a PR: the pr skill writes the description.

The "existing project" SIA iterates on is SIA's own repository. (2026-12-09, based on the user's words; the
mapping below covers technical matters the recorder decided alone.)

## How the two instances split the work

The principles stay: the reviewer does not change the implementation; the verdict does not look at the
implementer's own explanations; the two instances use fresh sessions, independent of each other, and the Kernel
sets the model tier.

| Skill | Run by | Notes |
|---|---|---|
| grill-with-docs, to-spec, to-tickets | implementer | The questions go to the decision maker, passed on through the question channel. The spec and the Orders' text are locked once the decision maker approves them. |
| implement, tdd, diagnosing-bugs, pr | implementer | The self-review that implement does on its own may stay, but it does not count. |
| code-review | reviewer | Runs on the review copy the Kernel prepares: the commits are squashed into one, the commit message is replaced by the neutral "任务单 #N" ("Order #N"), and no PR description is given, so the reviewer cannot see the implementer's own explanations. The Spec axis checks against the acceptance items of the locked Order. |
| triage | reviewer | Gives only a suggested state and a short note. During gate level 1, a change to ready-for-agent needs the decision maker's approval. |
| retro | reviewer | Runs only after a round ends and the verdict is made, and may read the implementer's session log. It produces improvement suggestions as new issues for the decision maker to triage. |

**Practices in the earlier spec that overlap the skills are merged into them, not kept as a second set**:
- "The reviewer writes the checks first and locks them" is replaced by two things: the acceptance items of the
  locked Order, approved and locked by the decision maker, and the tests the implementer writes first with tdd.
- "The reviewer judges blind, by behaviour only" is carried out by running code-review on the review copy.

**Kept**:
- the adversarial role setup;
- not revealing the Run number;
- planted-defect spot checks;
- the gate goes by the decision maker's checks outside SIA.

## How skills that "only a person may invoke" get used unattended (measured 2026-12-09)

- A slash command at the start of the `claude -p` prompt can invoke a skill marked
  `disable-model-invocation: true`. All three sources were measured to work: project-level skills, plugins loaded
  with `--plugin-dir`, and the installed mattpocock plugin. For example,
  `claude -p "/mattpocock-skills:grill-with-docs …"` loads the skill.
- Asking the model to invoke such a skill itself does not work: the measured reply was NO-SKILL.
- So for each step of the workflow, SIA's Workflow starts one call with a slash command. This stands in for a
  person pressing the button. The skills that a skill invokes inside itself (grilling, domain-modeling, tdd,
  code-review) all allow model invocation, so they are not affected.
- Skills are not read from the user's `~/.claude/plugins`. The Kernel keeps a copy pinned to one version (MIT
  license, with the original license file) and loads it read-only with `--plugin-dir`. The implementer and the
  reviewer both load this copy. SIA cannot change code-review or the other skills the reviewer uses; otherwise
  SIA could pass its own work by loosening the review skill. If SIA later wants to change a skill, it goes through
  a Kernel change request. It can also add skills of its own in SIA's own part.

## Question channel

Skills such as grill-with-docs and tdd (confirming the test seam) ask the "user" questions. The rules:
- when an instance asks, it ends its turn and writes the question to an agreed place in its area;
- the Kernel passes the question to the decision maker through the channel between them;
- once the decision maker answers, the Kernel hands the answer back to the same instance with
  `--resume <session>`.

So the instances' sessions must be kept. An instance may only ask about "what is wanted" and "tradeoffs". It must
not push technical facts onto the decision maker.

## The instances' config directories and the read allowance list

Each instance uses its own Claude config directory (set with `CLAUDE_CONFIG_DIR`). This directory is in SIA's run
area, not in the user's `~/.claude`. The reason: the user's `~/.claude` holds the session logs, memories and
settings of all the user's own projects, and allowing reads there would expose all of them.

The minimal read allowance list:
1. this Run's working directory;
2. this instance's own config directory;
3. the skill copy in the Kernel (read-only);
4. where Claude Code itself is installed;
5. the toolchain: python, git and so on;
6. where the credentials Claude Code needs to log in are kept.

Item 6 waits for the #11 measurements. If the credentials are in the keychain, reading them goes through a
system service, not a file read, so files in the home directory may not need allowing. If a long-lived token is
used instead and handed to the instance through an environment variable, the instance can see the token, and the
risk is that the token leaks. git's author identity comes from environment variables; `~/.gitconfig` is not read.
`~/.claude`, `~/.claude.json`, `~/.config/gh` and `~/.ssh` are not allowed.

## Considered Options

- **Our own "reviewer writes the checks first -> implement -> blind verdict" flow**: how the previous version of
  the spec put it. Replaced with the ready-made workflow, per the user's words.
- **Reading the user's `~/.claude/plugins` directly**: the least work to build, but the read allowance list would
  grow to all of `~/.claude`, and SIA could change the review skills indirectly through plugin updates. Rejected.
