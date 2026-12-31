# Target descriptions: whose repository a Line works on

Some of what SIA tells a station on a project's own Line depends on whose repository it is: what the closing note looks like, what a follow-up is called. These texts stand in a target description, and `sia/workflow.py` takes them from there (#497). What the reviewer is asked for, the first instructions of the default Line and the reasons a change note fails stand in `sia/kickoff.py` and `sia/change_note.py`.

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

A description holds only what differs from one repository to the next. A description that lacks a field, or has one of a wrong type, raises `TargetError` too.

| Field | What it is for |
| --- | --- |
| `name` | `SIA`, or the project's name. No instruction shows it. |
| `followup_prefix` | How the title of an issue begins that SIA makes of a review's follow-ups. SIA: nothing. A project: `[{name}] `. |
| `note` | The closing note that the reviewer writes. Its fields follow. |

| Field of `note` | What it is for |
| --- | --- |
| `sections` | Its headings. SIA: `What changed`, `What ran`, `What did not run`, `Returns`. A project: `What changed`, `What ran`, `How to try it`, `What was not done`. |
| `aliases` | Optional. Other spellings of a heading. Capital and small letters count as the same. SIA's `aliases` hold the old headings `改了什么` (What changed), `跑了什么` (What ran), `没跑什么` (What did not run), `退回几次` (Returns), so an old note still passes. |
| `legacy` | Optional. The old three headings of a project's delivery note (`做了什么`, What changed; `怎么试`, How to try it; `没做什么`, What was not done); a note with them still passes. Each must be an alias in `aliases`. |
| `number_section` | The section that has to begin with a number, or `null`. |
| `forbid_cost` | Whether the note may not say what anything cost: `true` for SIA, `false` for a project. |

What the reviewer is asked for when it writes the note stands in `sia/kickoff.py`: `NOTE_ASK` for SIA's own Orders and `PROJECT_NOTE_ASK` for a project's Order and for a reviewing station of a Line package. A note that does not pass is sent back with `kickoff.note_rewrite`, which asks again with the same text. The reasons a note fails stand in `sia/change_note.py`; `change_note.problems(text, note)` takes the `note` of the target description.

The Kernel reads the note under the key `change_note`, and puts a project's note into the text of its pull request.
A project's note is in English with its four headings, `What changed`, `What ran`, `How to try it` and `What was not done`; a note with the old three Chinese headings still passes (its `legacy` field).

## What a project's change must not hold

The Kernel hands a change back that touches `.github/`, or after which the project holds a submodule or a symbolic link whose target begins with `/` or has `..` in it. The builder is told only about `.github/`.

## Known gaps

- The `project` key does not say whether the review copy holds the tag `start`. It has none when the repository was empty at the start, and the reviewer is told to read everything then.
- SIA cannot see which files a project has. The builder of the default Line is told to read `AGENTS.md` first, also in a project that has none.

## Adding a description

Add a data file with the same fields, and choose it in `target.for_input`. `sia/tests/test_target.py` covers the fields and what the stations are told.
