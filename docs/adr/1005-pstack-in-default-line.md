# ADR-1005: The default Line's Implement and Review stations use pstack's ways

Status: accepted (#725).

The Kernel loads pstack 0.15.51 into every Claude Code instance from seed-launch-45 (ADR-0006). This record says how SIA uses it on the default Line and why. Only the two stations of the default Line are changed; other Lines, Line packages and the Station library are not.

## Decision

1. **Which Orders are bug fixes.** The default Line treats an Order as a bug fix when it has the `bug` label, or when its body has a line of its own saying `类型：修毛病` or `Type: fix` (in any case). Both forms count because the decision maker sets labels while whoever splits work can write the body line.

2. **Implementer, for bug-fix Orders only.** The implementer's kickoff adds one line to the handoff: put `"repro": {"check": "<command>", "before": "<failing output>", "after": "<passing output>"}` in `.sia/result.json` verbatim, because the reviewer reruns the check. The "fail first, then pass" method is not restated in SIA's prompt; the kickoff tells the implementer to read pstack's `poteto-mode` files, which carry it.

3. **Reviewer, on every default Line review.** The reviewer kickoff tells the reviewer to read pstack's `interrogate` skill and states its rules in one sentence: try to break the change, report only findings that were run, rerun each before reporting, and say what else the cause reaches. The longer rule with the four parts of each finding (title, command, printed output, expected result) is still `workflow.PROVE_RULE`, in the reviewer role brief. The default Line's short kickoffs do not carry it.

4. **Review of a bug-fix Order.** The reviewer kickoff includes the builder's latest `repro` as data, with each output clipped at `REPRO_OUTPUT_LIMIT`, and says to rerun the check on the start commit and on HEAD. If a part is missing, the prompt says which part is missing and that it is reason 1 for a fail. If the reviewer still writes a pass, SIA records the pass as a fail, returns it to the implementer and counts it toward returns. The prompt no longer asks the reviewer to paste the outputs into the change note; the change-note check only ignores lines copied verbatim from the repro inside code fences, so pasted output does not count as cost text or a section heading.

5. **How to use skills marked `disable-model-invocation`.** The rule is to read the skill files directly and follow them, not to use a slash command. The reasons: a prompt can start with only one slash command, and the reviewer's review turn already starts with `/mattpocock-skills:code-review`, the form the Kernel recognizes; a skill request goes through the Kernel's `SKILL_ROLES` table, which has only the `mattpocock-skills` skills, and adding pstack skills needs a Kernel change; Codex and OpenCode receive the same prompt (ADR-0017), and the Kernel's adapter only converts the `/mattpocock-skills:` prefix, so a `/pstack:` prompt would arrive as an unknown line; and `interrogate` as written needs three models and worktrees, which one reviewer cannot run, so SIA takes only its rules and the reviewer applies them alone.

6. **Skill file paths.** The pstack copy's absolute path changes with the Kernel version, so SIA writes the placeholder `{pstack}` and the Kernel replaces it in every instruction with the path of its copy that the program can read (ADR-0037). The older instruction to derive the path from the `mattpocock-skills` location (the "Base directory for this skill" line ending in `/vendor/mattpocock-skills/skills/...`, cut before `/vendor/` and joined to `/vendor/pstack`) remains in `workflow.PROVE_RULE`; the default Line's short kickoffs no longer carry it.

7. **Subagents.** When a subagent is used for this work, write `subagent_type` `general-purpose`, write `model` as `opus` (pstack's default for coding and judgment roles, written as the Agent tool's value), and give the absolute path of the skill file to read. Do not use `pstack:poteto-agent`: its file names a Cursor model and looks for skills in `~/.cursor/plugins`, which the sandbox does not have. This rule remains in `workflow.PROVE_RULE`; the default Line's short kickoffs no longer include it.

## What was not copied

- **Commit order is not evidence.** The review copy squashes the implementer's commits into one, so the reviewer cannot see a "failing check committed first" sequence. The evidence is the two outputs in the handoff and the reviewer's rerun on the start commit and on HEAD.
- **Codex and OpenCode stations.** The old record said the pstack-reading sentences would tell Codex and OpenCode not to look for pstack. Today the short kickoffs use `{pstack}` for every program and carry no such caveat, because the Kernel fills the placeholder with a copy the program can read (ADR-0037). The bug-fix gate that holds a pass without `repro` applies to every program.

## Tests

`sia/tests/test_pstack_default_line.py` covers these rules, including `test_whole_bugfix_run_through_the_real_entry`, which runs a bug-fix Order through the real entry from start to finish.
