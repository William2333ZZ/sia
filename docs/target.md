# Target descriptions: who the software Line works for

Many sentences in the prompts of the software development Line depend on the target: which repository it is, what to read before starting, what command checks the work, what closing note the reviewer writes, and whether a follow-up should improve SIA. These sentences live in a target description. `sia/workflow.py` does not hard-code them; it takes them from the description (#497).

## Which description is used

- If the orchestration input has no `project` key (SIA's own Runs), SIA uses its own description, `sia/targets/sia.json`. Prompts stay as they were.
- If the input has a `project` key (the Kernel sends work to a registered external project; ADR-0025), SIA builds the description from the template `sia/targets/project.json` and the fields of `project`.
- A present `project` key with value `null`, a missing field, or a wrong type is an error, not SIA. The Run ends as failed and says what is missing or wrong. `sia/target.py` raises `TargetError`; `sia/workflow.py` turns it into a failed ending.

`project` is fixed by the Kernel. `sia/target.py` checks its shape: `name`, `repo`, `branch` and `check_text` must be non-empty strings, `check` must be an array, and `empty` must be a boolean.

| Key | Type | Where it is used in the description |
| --- | --- | --- |
| `name` | string | Project name. Fills `{name}` in the template: the openings for both roles, the work brief and the follow-up title prefix. |
| `repo` | string | GitHub repository. Fills `{repo}` in the openings and the work brief. |
| `branch` | string | Target branch. Fills `{branch}` in the openings. |
| `check` | array | Only checked as an array; its items are not checked. The Kernel runs the check, and no prompt shows this array. |
| `check_text` | string | The check command on one line. Written verbatim to the builder and the reviewer, and fills `{check_text}` in the openings and the work brief. |
| `empty` | boolean | Selects the hint for `{first_hint}`. True uses `first_order`: the repository is empty and has no commits, so the first Order builds the smallest skeleton and content that makes the check run. False uses `not_first_order`: look at the repository root for `AGENTS.md`, `CLAUDE.md` and `README`, read them if present and ignore them if absent. |

The generated description also carries the checked `project` object under the key `project`. `sia/workflow.py` passes it to `sia/kickoff.py`, which reads `name`, `repo`, `branch`, `check_text` and `empty` directly for the default Line kickoffs and the Line preamble.

## Fields

The default Line now uses the short English kickoffs in `sia/kickoff.py`, which build their own openings, reading rules and closing note. The fields below that feed `workflow.brief()` are still part of every target description and are checked by `sia/target.py`; `workflow.brief()` fills the role briefs from them, and other Lines use the description's fields listed here.

| Field | What it is for |
| --- | --- |
| `name` | Name of the target: `SIA` in SIA's file; `{name}` in the project template. It is required but no prompt reads it directly. |
| `intro.implementer` / `intro.reviewer` | Opening of each role's brief: whose repository it is and what the implementation area is. `workflow.brief()` fills `@@INTRO@@` at the start of the role prompt. |
| `read_first.implementer` | What the builder reads before starting. SIA: read `docs/agents/lessons.md`. Project: `{first_hint}`, the check command, the warning that changing scripts or settings the check runs weakens it, the rules against changing `.github/`, adding symlinks out of the repository or submodules, and putting new dependencies in the project's own dependency list. |
| `read_first.reviewer` | What the reviewer reads before starting. SIA: read the running version's lessons with `git show <commit>:docs/agents/lessons.md`, not the copy's `HEAD`. Project: the start point, `{first_hint}`, the check command, the rule to treat changes to check scripts, check settings, `.github/`, symlinks and submodules as changes to the check, and the follow-up rules. |
| `pass_rule` | Extra condition for the reviewer to pass. `workflow.brief()` fills `@@PASS_RULE@@`. SIA: not worse after the swap than the running version. Project: no working project behavior broken and the check not weakened. |
| `regress_rule` | What counts as "the result goes wrong" in the reviewer's fail rule. `workflow.brief()` fills `@@REGRESS_RULE@@`. |
| `work_brief` | Text on what the work must deliver. `sia/target.py` requires the placeholder `@@REQUEST@@`, the place for the request text. No current prompt reads this field. |
| `review_range` | The part of the change the reviewer reviews. Used in a Line package's review prompt: "Review the repository in `copy/`: ...". SIA: the change from the commit described as `基线` to `HEAD`. Project: all changes in this Run, starting at the commit described as `基线`; if not found, everything in the repository. |
| `followup_prefix` | Prefix added to the title of the issue made from automatic follow-ups. SIA: empty. Project: `[{name}] `. |
| `not_adopted` | Reminder added when wrap-up ends as failed: the change was not adopted, the review copy's `HEAD` is the unadopted candidate, and issues must reproduce the problem on the baseline. SIA uses `换上` and `基线`; the project file uses `交付` and `起点提交`. On the default Line, `sia/kickoff.py` supplies its own short version instead. |
| `after_land` | Time phrase put into the reviewer prompt's rule about what would really go wrong. `workflow.brief()` fills `@@AFTER_LAND@@`. SIA: `换上后`. Project: `合并进项目后`. |
| `pass_next` | Required string in both files. No current prompt reads it: the message after a pass comes from `sia/kickoff.py`. |
| `wrapup_extra` | Optional; only the project file has it. Appended to the wrap-up prompt of a project Run that uses its own Line (the default Line's short wrap-up does not use it): issues filed in project Runs with `file_issue` are created in SIA's repository with the project's label and count as the project's follow-ups; use `file_issue` only when the problem is in SIA's Line itself, with a title starting `[SIA]` and the first sentence saying so. |
| `source_close` | Optional; only SIA's file has it. Placed before the closing-note prompt in a Line package's review prompt: if the Order says `取自 #N`, list in the `改了什么` section the source Orders that can be closed when this Order is done. Only list them; the decision maker closes them. The default Line has its own source-issue line in `sia/kickoff.py`. |
| `lessons_doc` | Optional; only SIA's file has it. Path to the lessons document: `docs/agents/lessons.md`. `sia/target.py` does not check it; `sia/workflow.py` reads it as `LESSONS_DOC`. |
| `note` | The closing note the reviewer writes. It is an object with the fields below. |

### `note`

| Field | What it is for |
| --- | --- |
| `label` | Name of the note in messages: `变更说明` in SIA's file; `交付说明` in the project file. |
| `sections` | Non-empty list of section names. SIA: `改了什么`, `跑了什么`, `没跑什么`, `退回几次`. Project: `做了什么`, `怎么试`, `没做什么`. |
| `aliases` | Optional object mapping other heading spellings to section names; heading matching ignores case. SIA's file maps `What changed`, `What ran`, `What did not run` and `Returns` to its Chinese sections. The project file has no aliases. |
| `template` | Template shown to the reviewer. `sia/change_note.py` rejects a section that still copies the template text. |
| `prompt` | How the reviewer delivers the note: write `change-note.md` in the review area root and put the same text in the `change_note` field of `.sia/result.json`. |
| `number_section` | Section that must start with a number, or `null`. SIA: `退回几次`. Project: `null`. |
| `skipped_section` | Section for checks or work that were not done. It must be one of `sections`. The tool rule tells the reviewer to write rejected commands here. SIA: `没跑什么`. Project: `没做什么`. |
| `forbid_cost` | Boolean. True forbids writing what anything cost in the note: SIA `true`; project `false`. |

Two more keys exist only in `project.json`: `first_order` and `not_first_order`. `sia/target.py` chooses one from `empty` and puts it into `{first_hint}` followed by a newline; it removes both keys before the final check.

`@@COPY@@` in any string is replaced with the review copy directory name (`copy`). In the project template, `{name}`, `{repo}`, `{branch}`, `{check_text}` and `{first_hint}` are replaced once; braces in the values are not replaced again. `@@REQUEST@@` is only required in `work_brief`; `sia/target.py` does not replace it.

## Closing note

The key is always `change_note` (the Kernel reads this key). Section names, template and prompt come from the target description; `sia/change_note.py` parses and checks the note in the same way for both.

- SIA: `变更说明`, with four sections `改了什么`, `跑了什么`, `没跑什么`, `退回几次`.
- Project: `交付说明`, with three sections `做了什么`, `怎么试`, `没做什么`, in plain words for the Requester. The Kernel puts it in the project repository's PR body.

On the default Line, `sia/kickoff.py` asks for its own short English change note (`What changed`, `What ran`, `What did not run`, `Returns`); other Lines take the note from the target description.

## What holds in a project Run

- Builder: do not change files under `.github/`; do not add symlinks pointing outside the repository or submodules (the Kernel hands such changes back); put new dependencies in the project's own dependency list.
- Reviewer: is told the check command. The check runs scripts in the repository. If the candidate changed scripts or settings the check uses (for example a `package.json` test script, test settings or CI settings), review it as a change to the check and say what changed and whether it weakens the check. Changes under `.github/`, symlinks out of the repository and submodules must also be named.
- Follow-ups: follow-ups work as usual, and the combined issue title gets the `[{name}] ` prefix. Do not file follow-ups to improve SIA itself unless the problem is in SIA's Line itself. Issues from follow-ups and `file_issue` in a project Run are created in SIA's repository, carry the project's label and count as the project's follow-ups. Use `file_issue` only when the problem is in SIA's Line itself; such an issue has a title starting `[SIA]` and its first sentence says the problem is in SIA's Line itself.

## Known gaps

- Whether the review copy of a project Run has a commit tagged `start` is not in the `project` key. The project template says to start from the commit described as `基线`, and if no such commit is found to treat everything in the repository as the change; this also applies to the first Order of an empty repository. The default Line's short review prompt in `sia/kickoff.py` uses the tag `start`: the change from tag `start` to `HEAD`, or everything in the repository when the copy has no commit named `start` (an empty project repository). The `project` key does not carry which of these applies.
- On a failed wrap-up, new issues in a project Run reproduce the problem on the start commit (`起点提交`), so they do not depend on a commit name.
- In a project Run on a non-empty repository, the orchestration cannot see which files the project repository has, and the `project` key does not carry that information. The prompt (`not_first_order` in `sia/targets/project.json`) therefore always says: `开工前先看仓库根目录有没有 AGENTS.md、CLAUDE.md、README，有就先读；没有就不用管。` It cannot leave out the files that are absent. The decision maker accepted this; the Kernel will not add a field for it.

## Adding a description

There are two descriptions now: SIA's own and the one built from `project`. To add another, add a data file with the same fields and decide in `sia/target.py` when it is selected (`target.for_input`). `sia/target.py` checks the fields when a description is loaded and lists the bad ones in `TargetError`; tests such as `sia/tests/test_target.py` cover the fields and the generated prompts.
