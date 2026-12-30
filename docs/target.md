# Target descriptions: whose repository a Line works on

Some of what SIA tells a station on a project's own Line depends on whose repository it is: which change is reviewed, what the closing note looks like, what a follow-up is called. These texts stand in a target description, and `sia/workflow.py` takes them from there (#497). The first instructions of the default Line stand in `sia/kickoff.py`.

## Which description is used

- SIA's own Runs have no `project` key in the orchestration input. They use `sia/targets/sia.json`.
- A project's Run has one, and the Kernel fills it (ADR-0025). SIA takes the template `sia/targets/project.json`, puts the project's name in place of `{name}` and adds the object under the key `project`.
- When `project` is `null`, lacks a key or has one of a wrong type, `sia/target.py` raises `TargetError`. The Run then ends as failed and says what is wrong.

`sia/kickoff.py` reads these keys, all but `check`, for the first instruction of each station of a project's Run.

| Key | Type | What it is |
| --- | --- | --- |
| `name` | non-empty string | The project's name. |
| `repo` | non-empty string | Its repository. |
| `branch` | non-empty string | The branch that gets the finished change. |
| `check` | array | The check command as the Kernel runs it. No instruction shows it. |
| `check_text` | non-empty string | The check command on one line, as the builder and the reviewer read it. |
| `empty` | boolean | Whether the repository has no commit yet. The builder is then told to build the smallest skeleton first. |

## Fields

A description that lacks a field, or has one of a wrong type, raises `TargetError` too.

| Field | What it is for |
| --- | --- |
| `name` | `SIA`, or the project's name. No instruction shows it. |
| `review_range` | Which change the reviewer reads. |
| `followup_prefix` | How the title of an issue begins that SIA makes of a review's follow-ups. SIA: nothing. A project: `[{name}] `. |
| `not_adopted` | What the wrap-up adds after a failed review: the change was not taken, so reproduce a fault on the start commit before you file it. |
| `wrapup_extra` | Optional, only in the project file. What it adds to every wrap-up: an issue filed with `file_issue` goes to SIA's repository, so file one only when the fault is in SIA's Line itself, with a title that begins with `[SIA]`. |
| `source_close` | Optional, only in SIA's file. When the Order says `取自 #N`, the note lists which source issues can be closed. |
| `note` | The closing note that the reviewer writes. Its fields follow. |

| Field of `note` | What it is for |
| --- | --- |
| `label` | What messages call the note: `变更说明` for SIA, `change note` for a project. |
| `sections` | Its headings. SIA: `改了什么`, `跑了什么`, `没跑什么`, `退回几次`. A project: `What changed`, `What ran`, `How to try it`, `What was not done`. |
| `aliases` | Optional. Other spellings of a heading. Capital and small letters count as the same. |
| `legacy` | Optional. The old three headings of a project's delivery note `交付说明` (`做了什么`, `怎么试`, `没做什么`); a note with them still passes. Each must be an alias in `aliases`. |
| `lang` | Optional. When `en`, a reason a note fails is said in English. |
| `template` | What the reviewer is shown. `sia/change_note.py` refuses a section that still holds this text. |
| `prompt` | How the reviewer hands the note over: as `change-note.md` in the review area and as `change_note` in `.sia/result.json`. |
| `number_section` | The section that has to begin with a number, or `null`. |
| `forbid_cost` | Whether the note may not say what anything cost: `true` for SIA, `false` for a project. |

The default Line asks for a note of its own, in English and with four sections: `What changed`, `What ran`, `What did not run` and `Returns`. The Kernel reads the note under the key `change_note`, and puts a project's note into the text of its pull request.
A project's note is in English with its four headings, `What changed`, `What ran`, `How to try it` and `What was not done`; a note with the old three Chinese headings still passes (its `legacy` field).

## What a project's change must not hold

The Kernel hands a change back that touches `.github/`, or after which the project holds a submodule or a symbolic link whose target begins with `/` or has `..` in it. The builder is told only about `.github/`.

## Known gaps

- The `project` key does not say whether the review copy holds the tag `start`. It has none when the repository was empty at the start, and the reviewer is told to read everything then.
- SIA cannot see which files a project has. The builder of the default Line is told to read `AGENTS.md` first, also in a project that has none.

## Adding a description

Add a data file with the same fields, and choose it in `target.for_input`. `sia/tests/test_target.py` covers the fields and what the stations are told.
