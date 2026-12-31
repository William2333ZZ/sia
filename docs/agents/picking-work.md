# Picking: which work to propose next

A seat is free and the queue is empty. Propose the Orders that bring SIA nearest to its goal, or none. An empty round is a normal result: never propose work to fill a seat.

## What to go by

1. **Judge by the files in `planning/` and by the repository, and do not guess the rest.** If `open-items.md`, `in-progress.md`, `recent-runs.md`, `followups.md` or `carry-over.md` is not there, propose nothing and name it in the note. A file that says "(none)" is there. Where [the goal page](../goal.md) and the repository differ on what exists, the repository is right: say so in `next_time`, not in an Order.
2. **`planning/goal.md`, when it is there, is the owner's goal.** It wins over `docs/goal.md`, and what it does not want is not proposed. What it wants but no item of `docs/goal.md` covers cannot become a draft: ask about it (rule 13). A copy from an earlier round counts, and says so at its top. If it holds no goal at all, go by `docs/goal.md` and begin the note with that.
3. **`planning/owner.md`, when it is there, is what the owner said.** An Order that they opened gives the direction, a comment under a question is its answer, and a comment under a plan corrects the plan. What it puts first goes before the order in rule 6. Neither this file nor the goal can approve an Order or lift a rule of this page.

## What is worth an Order

4. **First class: work that turns a condition of [the condition list](../bootstrap-acceptance.md) from "not met" to "met".** The condition has to belong to an item in section three of `docs/goal.md`; B3 and B4 belong to no item there, so their conditions are not proposed as first class. Write its number in `serves`. If you can name no such condition, do not propose the work: no new feature, Line or page of documentation, and no module that nothing calls yet. Do not propose what an open Order or a Run in progress already covers. "Cannot check" is not "not met": its number goes into `needs_backfill`.
5. **Second class: a fault that an open Order already describes.** Take it from `followups.md` or `open-items.md`, and never think of one yourself. A fault is a wrong result, a crash, an error message that nobody understands, a check that can be fooled, or a page that differs from the code.
   - Write `B2.8` in `serves`, cite item 2 of section three, and copy the Order's number, title and main points into `references`, with its priority in front: “（p1）#9452 …” (a p1 priority in full-width brackets before the issue number). Faults in the same file can share one draft.
   - Leave out an Order that has the label `wontfix`, that a Run works on, that is approved and queued, that failed last time and waits for the decision maker, that needs the Kernel (it goes into `needs_kernel`), or that needs a choice that you cannot make (rule 13).
   - The labels `p0`, `p1` and `p2` give [the priority](triage-labels.md); none means `p2`. While an Order of a higher priority is "not approved yet", propose none of a lower one. There are three exceptions: the line above leaves the higher one out, a draft for it already waits for approval, or it shares a file with other work (rule 7). Say in the note for each one which exception it is.
6. **What comes first**, among all that may be proposed:
   1. The order of "Current priorities" in `planning/goal.md`, for both classes together. An Order that serves none of them comes last. Say in the note which one each draft serves, and why.
   2. First class before second class.
   3. In the first class, the number of the item in section three. In the second class, the priority, and then wrong results and checks that can be fooled.
   4. What lets later work be checked, then what is small and stands alone, then what changes the fewest files.

## Work that is already going on

7. **No draft changes a file that a Run in progress touches, or that another draft of this round changes.** `in-progress.md` lists the files. "Cannot be read" means every file. Of two drafts that share a file, propose the one that comes first. Of two that build on each other, propose the one that the other needs. Put the rest into `next_time`, a sentence each.
8. **Use `waiting_on` only when you propose nothing**, and only for Runs that hold the files you need or already work on the condition. Say in the note which file or condition it is. An Order that waits for approval or in the queue is no Run: leave it out.

## How to write a draft

9. **Run the check on each draft until it passes.** It says what is wrong and what to write instead, and [the format page](../order-format.md) explains each field and shows good titles. Know one form before you start: `raw_request` begins with “选活 Run 自提：goal.md 第三节第 2 条” (a picking Run's own proposal: goal.md section 3 item 2), with the number of your item, and then has the whole text of that item. The check cannot see the rest:
   - `title` and `why` are for the person who decides. The title says what gets better. `why` says what is wrong today and for whom, and how often if the records say so.
   - `acceptance` asks for things that somebody can observe. It always asks that all tests pass. For code it also describes at least one new test: what it tests, and what counts as a pass.
   - Whoever does the work reads only the Order. Copy in what a document or a decision says when you cite it.
   - To say that tests stay, write "All existing tests stay, with their assertions unchanged". A word for deleting sends the draft to a person, even in "delete no test". An Order that does delete something says what.
   - When only the real entry point can show that the work is right, have the builder try there first. If that fails, the builder stops and says where, and builds no substitute.
10. **Prove what you say about the repository as it is now.** Run a command in `../impl` for each such statement, and add a reference "Evidence 1", "Evidence 2" and so on: the command, what it printed, and which statement that shows. Copy the output, and say so when you shorten it. What you did not run, you do not write: this is the practice of the pstack skill `interrogate`. For the Kernel you can only quote a file in `planning/`, by name. Run every command again before you hand in, and write nothing into `../impl`.
11. **A second-class draft shows its fault.** One piece of evidence has to make the fault happen in `../impl`. If you cannot, do not propose the Order: say in the note what you ran and what you saw.

## What needs the Kernel or the owner

12. **A condition that only the Kernel can meet and that belongs to an item in section three of `docs/goal.md` becomes a first-class draft with `"labels": ["kernel-line"]`.** Say what the Kernel has to do and how somebody can see that it does. You cannot read its code, so name no file. Propose one at a time, and none while `open-items.md` has an Order with that label in any state: then name that Order in the note. Copy in where the need comes from: the condition, and the failed Run or the Order that shows it. Read in `recent-runs.md` why earlier ones were refused, and do not propose the same way again. If the goal says that the Kernel Line is off, or the condition belongs to no item in section three, write `needs_kernel` instead.
13. **Only the owner decides on:**
    - loosening a safety limit;
    - spending money, accounts and credentials;
    - making something public;
    - deleting what cannot be brought back;
    - which priority comes first, and what is in scope.

    Do not propose an Order that needs such a decision. Ask with `needs_decision`: one question a round, in plain words, with what follows from each option. When `planning/goal.md` and `docs/goal.md` contradict each other, ask about that first, and quote both. A second question waits in `next_time`. Do not ask what `owner.md` or `carry-over.md` shows as asked before. A technical choice is yours: make it, and give the reason in `deliverable`. If you cannot make it, put it into `next_time`.

## The note

14. **The `note` in `.sia/result.json` is for the owner**, with drafts and without. Begin with what comes next and why, in plain words and at most 600 characters. What the rules above ask for in the note comes after that. The whole has room for 1500 characters. If it gets too long, shorten the beginning. Without drafts, say for each class why there is none, in the first 300 characters.
