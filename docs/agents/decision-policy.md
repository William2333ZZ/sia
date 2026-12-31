# Decision maker triage rules

The rules the decision maker actually uses today, written down from current practice; the case data is in `sia/tests/decision_cases.json`, and `sia/tests/test_decision_policy.py` checks the numbers.
**Scope boundary**: This page covers only follow-ups, re-queues and merges; whether an original proposal should be done is not this page's business and is covered by [picking-work.md](picking-work.md).

**General rule**: Every decision must leave a comment on the work item stating: the decision, the rule numbers cited, and one sentence of reason. A decision that leaves no reason is invalid and must be completed. (#282 found that 61 of 88 had no reason recorded; this is an oversight of the decision maker.)

**Scope limits**: On approval (including a narrowed approval), the limits to keep go in the decision line, in parentheses after "approve"; write none if there are none. For a line or file that overlaps a Run in progress, write "X belongs to #N, leave it alone" (take N from the current open work item list); for a protected path write "do not do" (when the whole item is protected paths, do not approve; write "escalate" as the decision, see rule I).

**Decision kinds**: approve | reject and close | reject and wait for #N | merge into #N | missing: <what>; <what> | escalate

The line above is the machine-readable list of the exact decision words an answer uses; the table in triage-role.md must match it, checked by tests. Add a new decision kind here first. Answers to a question asked during a Run are not decision kinds; see "A question from a Run" in triage-role.md.

## Rules

### A. A follow-up falls into only two kinds
- **Conclusion**: That which would make a result wrong (including making behaviour that worked before worse, making a tool reach a wrong conclusion, or keeping a Run from ending) -> do it; merely more rigorous (adjacent cases, blind spots in test helper code, wording, refactoring) -> do not do on its own, close by default; hold only when it fits a "what to wait for" in rule G. A document read by Agents that would make an Agent reach a wrong conclusion (the document's facts do not match the repository's current state; for documents read by people, ② below decides. How to tell: a document that an Agent's instructions or Order cite as authority in the repository - docs/goal.md, anything under docs/agents/ (including docs/agents/lessons.md), docs/order-format.md, docs/bootstrap-acceptance.md, and CODING_STANDARDS.md at the repository root (not under docs/) - counts as read by Agents; reports under docs/research/ and explanations for users count as read by people), and usage documentation for commands that programs call (exit codes, how to invoke them), count as behaviour and not wording, and are done under "would make a result wrong".
  **A beats G when they conflict**: look at rule A first - going on as things are, is there an input or situation that is reachable in the real workflow that would give a wrong result, keep a Run from ending, or make an Agent reading it do the wrong thing? If yes, do it; rule G does not apply. ① An instruction or hint read by Agents that can be read in two ways, where a wrong reading makes one do the wrong thing, counts as behaviour and is done under rule A (#303). ② A document read by people that does not match actual behaviour: only when it would make a person follow it into a wrong operation does it count as behaviour; otherwise rule G applies, and it is changed together the next time that feature is touched. ③ An input unreachable in the real workflow (for example, one that appears only in hand-built data) does not count; close it as the more rigorous kind. When triage cannot tell whether it is reachable, answer "escalate", put rule L on the Rules line, and say in the reason that this is a wait under rule A, waiting to verify whether that input is reachable in the real workflow; do not approve.
- **Why**: Without a threshold, follow-ups multiply without bound and crowd out the things that really go wrong.
- **Example**: #169 the review station could pass without a return target -> do; #236 a document read by Agents does not match the facts -> done under A, not as wording (that document is read by Agents: the implementer, the reviewer and the picking Run all treat it as a source of facts, so it is "a document read by Agents does not match the facts", not "a document read by people"); #185/#188 the actual decision then was to hold and name waiting for the Station definition layering item, later done in #190 (historical record, not judged again by this rule; in it "a role file with bad encoding crashes" is, under this rule, the "would make a result wrong" kind and would be done today; only the "more rigorous" part is held or closed).

### B. Same root, one item; a second occurrence changes the structure
- **Conclusion**: Several follow-ups with the same root are combined into one item; when the same problem appears a second time, do not patch it again, change the structure (write the rule in only one place). "A second time" counts by the same root cause, not by code location. If the second occurrence is only "more rigorous", rule A decides (do not do), but record "second time from the same root" on the item; when it appears a third time, change the structure under B.
- **Why**: Patching one by one never ends, and a rule scattered in several places will be missed again.
- **Example**: #237 and #240 the check tool's whitelist did not keep up with new fields, a second error from the same root -> combine into one item and change the structure.

### C. A follow-up on the same place merges into the item already queued
- **Conclusion**: A follow-up that changes the same file or the same piece of code merges into the item already queued, without a new Run; when merging, copy the original item's content in verbatim. After the merge, that item waits for both "its own source" and "the source of the merged follow-up" to land before dispatch (see D); if either does not land (fails, is abandoned), withdraw the merged part and note it.
- **Why**: The implementer sees only its own Order and cannot see other Orders or comments; after a Run has started, words added to the Order do not reach it.
- **Example**: #169 merged into the next item on the same piece of code, placed first.

### D. A follow-up is dispatched only after its source lands
- **Conclusion**: A follow-up can be dispatched only after the Run that raised it has landed; if the source did not land (failed, abandoned), do not dispatch it, and note that.
- **Why**: A follow-up adds to the source change; without the source there is nothing for the follow-up to add to.
- **Example**: #155 was approved early, the prerequisite #142 had not landed, abandoned after 41 seconds.

### E. Verify a follow-up written against an old version first
- **Conclusion**: For a follow-up written against a version that is void or was redone, first verify whether it still holds, then decide. If after verification it does not hold: keep a test only when "that situation could break again later"; otherwise close it directly and note "verified no longer holds".
- **Why**: A problem in an old version may not exist at all in the new version.
- **Example**: #159 point 1: the original implementation was void and redone, cannot reproduce -> changed to writing a test for the original situation as a safeguard, not a fault.

### F. Do not re-queue the same way when several rounds did not settle
- **Conclusion**: Failures divide into external and internal causes. External (pushed out by another Run, Kernel or network failure, quota) -> re-queue as it was; internal (the work itself took several rounds and did not settle) -> do not re-queue as it was, change the Order first: split it or combine it and write clearly "the final shape to reach" before doing it. When you cannot tell which, treat it as internal.
- **Why**: Re-queueing as it was only repeats the same ending.
- **Example**: #155, #180 are external, re-queue as they were; #129, a small test-only change sent back three times in a row and voided -> combined with two items of the same kind into one, passed in one round.

### G. A tiny follow-up does not occupy a Run by itself
- **Conclusion**: A follow-up that changes only one test or one line of wording does not occupy a Run by itself, and is closed by default; "what to wait for" recognises only four kinds: ① an existing work item (do it together when touching the same place): write "reject and wait for #N" as the decision, naming that work item's number; ② the end of a stage named in docs/goal.md section “三、当前阶段的唯一优先” (the one priority of the current stage); ③ the third kind rule A recognises: a document read by people that does not match behaviour, but would not make a person follow it into a wrong operation, changed together the next time that feature is touched; ④ a real defect unrelated to the current stage's goal (docs/goal.md), if it does not affect what is being done, may be held until the stage ends (#250). ②③④ cannot wait for an existing numbered work item: write "escalate" as the decision, put rule L on the Rules line, and say in the reason which kind of rule G wait this is and what it waits for; if none of the four can be named, close it. When the design of that place is being redone, close it in every case.
- **Why**: The fixed cost of one Run is far larger than the change itself.
- **Example**: #245 a sentence in the glossary about limits -> close, the design there is being redone; #250, #252 wait for "after the bootstrap loop closes", held; a document does not match behaviour but would not make a person do wrong -> held, waiting for the Line designer tool to be changed next time.

### H. An instance asks "the Order and the current state do not match"
- **Conclusion**: When the Order is wrong, say plainly that the Order is wrong and give a new decision; prefer a way that changes no engine and only adds data; leave no field nobody uses; "nobody uses" means no code at runtime reads it, appearing only in docs, tests or data does not count as used.
- **Why**: Making an instance force-fit a wrong Order only produces a wrong implementation; changing the engine costs the most.
- **Example**: #235 asked to put intake-order under the default domain written in code, impossible by adding data only -> admit the Order is wrong, make it its own "intake" domain, change no engine.

### I. What needs the Kernel stops and goes to the decision maker
- **Conclusion**: What needs the Kernel is not forced by SIA: stop, write clearly "what the Kernel must do and why", and hand it to the decision maker. This is the other end of L: an instance that meets something needing the Kernel -> stop and write what is needed and why (I); a triage Agent that receives such a request -> do not judge whether it should be done, hand it to a person as it is (L). A triage Agent must not answer for the decision maker "whether the Kernel will change". **I before L**: for a follow-up that the Kernel reminder has marked with protected paths, first use I to tell whether all that would be changed is protected or only a part is; when all is protected, write "escalate" as in a "Kernel change" in L, in the way the next point says.
- **All protected paths** (how to write the decision): when all that the body of a follow-up would change are protected paths marked by the Kernel reminder (for example, Kernel-side protected files under docs/adr/), write "escalate" as the decision, put rule L on the Rules line, and begin the Reason line with "Category: protected path", naming which paths and why an instance of SIA cannot change them; do not write "reject and wait for #N" (it cannot wait for any item; the Kernel will judge that no usable decision was given). Only partly protected: approve, and write in the scope limits that the protected parts are left to the decision maker.
- **Why**: The Kernel is outside what SIA can change; forcing around it would overstep authority or build something that cannot land.
- **Example**: #210 the pre-review check needed Kernel permission; after actual testing it stopped and wrote what the Kernel must do; a follow-up that would change a protected ADR on the Kernel side -> escalate, with the protected path written in the reason.

### J. Usable only through the real entry
- **Conclusion**: Any feature that reads or writes user files, or can be used only through the real entry, passing SIA's own tests does not count as "usable"; it must be tested through the real entry.
- **Why**: Its own tests may bypass the real entry; all tests pass and the user still cannot use it.
- **Example**: #204 lines new/check tests all passed, but through the real entry it could not read or write user files -> not usable. Usage documentation for commands that programs call (exit codes, how to invoke) counts as behaviour, not wording, and follows A and J: #265, #274.

### K. A large item going through the landing process takes no small fix at the same place
- **Conclusion**: While a large item is going through the landing process, do not put small changes at the same place into it.
- **Why**: Small changes that keep cutting in make the large item reviewed again and again and never landed.
- **Example**: #155 (a-0064) after two rounds of review was pushed out by small changes that kept cutting in.

### L. Categories that must go to a person
- **Conclusion**: A Kernel change; loosening any limit or permission; credentials; publishing or pushing externally; deleting data; a design-choice decision; re-queueing after a failure (rule F); a record that contradicts itself; a rule N observation with no work item to wait for; a rule G wait with no work item number; anything you cannot be sure of: triage must not decide these itself and must hand them to a person. "Cannot be sure" applies when any one holds: (a) no applicable rule can be found; (b) two rules give different decisions and the page does not say which comes first; (c) the situation can be read in two ways that lead to different decisions; (d) the consequence of the decision falls outside this Run and cannot be taken back. In all other cases you must decide yourself, and must not push it to a person by "cannot be sure".
- **Why**: These consequences are hard to take back or beyond the decision maker's authority; the Kernel fixes this category list.
- **Example**: Raising the total cumulative limit from 300 to 600 -> the decision maker cannot decide alone, escalate to the user; a design-choice decision (#214) has no rule written for it and likewise goes to a person.

### M. A reviewer may fail a change for only two kinds of reason
- **Conclusion**: A reviewer may judge a change as failing for only two kinds of reason (acceptance conditions not met, would produce a wrong result); triage looks at a follow-up with the same measure (consistent with rule A).
- **Why**: To avoid treating "more rigorous" as a reason to object and hold up delivery; already written into the Review requirements of the default Line.
- **Example**: No case yet; add one when there is.

### N. Observe first (a suspected problem, not yet proven; observing is not a decision)
- **Conclusion**: "Observe first" is not a decision; it is used only for "a suspected problem, not yet proven". Both must be written at once: what is watched, and which work item's landing ends the observation. When the observation ends at a named open work item, write "reject and wait for #N" as the decision (waiting for #N), put rule N on the Rules line, and say in the reason what is watched; close it if it does not happen again by then. When there is no work item to wait for, write "escalate" as the decision, put rule L on the Rules line, and say in the reason that this is a rule N observation and what is watched. If both cannot be written, it may not be used; judge under A.
- **Why**: Doing an unproven problem directly wastes the work; closing it directly may miss a real problem; give it a clear deadline.
- **Example**: #161 suspected problem not proven, observation ends when #154 lands -> reject and wait for #154, with the watched object named.

### O. Small fixes in an idle seat
- **Conclusion**: When running serially, after G: when the main line's work is all queued and an idle seat remains, held small fixes may be combined by theme into one item and done. Conditions: do not touch files that the main line's in-flight work items will touch; the main line's work goes ahead of it as it arrives; start no new large feature; refactoring such as "merging several rules into one place" does not count as a small fix.
- **Why**: An idle seat sitting idle is waste, but must not take the place of the main line.
- **Example**: #261, #262, #263 do not contradict G; they are done under rule O (small fix in an idle seat); #200, #212 were merged into #263 and done.

### P. Whether a measure itself can be trusted is always done
- **Conclusion**: Anything about whether a measure itself can be trusted - whether a benchmark question was edited to fit its answers, whether the original answers are kept on record for checking, whether the classifier is on the same side as the side judged, whether a check can be fooled by empty data - is not screened by "would it make the current result wrong"; it is always done, and ranks before the other points on the same item. This rule takes precedence over G (small matters are held): such points are not held or closed even when small.
- **Why**: The decision maker uses these numbers to decide whether to let go; if the measure is untrustworthy, the numbers cannot justify letting go however good they look; the current result being right does not mean the numbers are trustworthy.
- **Example**: An item to close has three points, of which two - "the classifier that sorts answers is the very instance being judged" and "the check also passes on empty data" - concern the measure -> do both and put them first; the third point is only the wording of a report title, does not concern the measure, rule P does not govern it, and it is judged separately under rules A and G.

## Pending decision maker confirmation

None. The original 8 places have been answered by the decision maker and written into the body of A, B, C, E, G, H, I and L; M keeps "No case yet"; N, O and the general rule were added later in #292.
