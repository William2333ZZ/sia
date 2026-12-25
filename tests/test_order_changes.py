"""What a change does to the text of an approved Order (kernel/order_changes.py).

A person says yes or no by that, so it is held to two promises. Both texts can be read in it whole. And what may be folded
away stays as it is, in a part of the Order in which nothing changes. Most samples are tricks with which independent readers
hid a change from earlier versions.
Rerun: bin/test tests.test_order_changes
"""

from __future__ import annotations

import random
import re
import time
import unittest
from unittest import mock

from kernel import order_changes
from kernel.order_changes import IN, ONLY_BLANKS, OUT, REACHES, SAME, STAYS, Changes, Row, compare
from kernel.order_drafts import DRAFT_HEADINGS

ORDER = "A list.\n\n## Done when\n- It opens.\n- It never deletes a file.\n- It prints.\n\n## Not included\n- Colours.\n"
KEEPS = "- It never deletes a file."
SIGNS = {STAYS: "", OUT: "[-]", IN: "[+]"}


def drawn(change: Changes) -> list[str]:
    """Each line: what goes out in [-…], what comes in in [+…], and one that is far after a full stop."""
    return [("." if row.far else "") + "".join(f"{SIGNS[x.how][:2]}{x.text}{SIGNS[x.how][2:]}" for x in row.pieces) for row in change.rows]


def near(change: Changes) -> str:
    return "\n".join(x for x in drawn(change) if x[:1] != ".")


def text(rows: tuple[Row, ...], but: str) -> list[str]:
    return [x for row in rows if (x := row.text(but)) is not None]


class InItsPlace(unittest.TestCase):
    def test_a_line_that_goes_out_or_comes_in_stands_where_it_was_or_will_be(self):
        order = ORDER + "\n## Line\nThe usual one.\n\n## Where it comes from\nAn issue."
        after = order.replace("- It opens.", "- It opens at once.").replace("- It prints.", "- It prints.\n\nOn paper too.").replace("The usual one.", "A new one.")
        self.assertEqual(drawn(compare(order, after)), [
            ".A list.", ".", "## Done when", "[-- It opens.]", "[+- It opens at once.]", KEEPS, "- It prints.", "[+]", "[+On paper too.]", "",
            ".## Not included", ".- Colours.", ".", "## Line", "[-The usual one.]", "[+A new one.]", "", ".## Where it comes from", ".An issue."])

    def test_in_a_long_text_too_only_what_changes_goes_out_and_comes_in(self):
        old = [x for n in range(200) for x in (f"- Item {n}.", "")]
        new = ["- A new one.", *old[1:-2], "- Another new one."]
        change = compare("\n".join(old), "\n".join(new))
        self.assertEqual([x for x in drawn(change) if x[:1] == "["], ["[-- Item 0.]", "[+- A new one.]", "[-- Item 199.]", "[+- Another new one.]"])

    def test_beyond_its_limits_more_goes_out_and_comes_in_and_nothing_is_lost(self):
        old, new = "a\nb. c.\nd\ne", "x\nb. y.\nd\nz"
        self.assertEqual(drawn(compare(old, new)), ["[-a]", "[+x]", "b. [-c.][+y.]", "d", "[-e]", "[+z]"])
        alike = ["[-a]", "[+x]", "b. [-c.][+y.]", "d", "[-e]", "[+z]"]
        for limit, shown in (("MAX_ALIKE", alike), ("MAX_LOOKS", alike), ("MAX_PAIRS", ["[-a]", "[-b. c.]", "[+x]", "[+b. y.]", "d", "[-e]", "[+z]"]),
                             ("MAX_IN_A_LINE", ["[-a]", "[-b. c.]", "[+x]", "[+b. y.]", "d", "[-e]", "[+z]"])):
            with self.subTest(limit), mock.patch.object(order_changes, limit, 0):
                self.assertEqual(drawn(compare(old, new)), shown)

    def test_two_lines_with_a_sentence_in_common_are_one_with_a_change_in_it(self):
        for old, new, one in (("One. Two. Three.", "One. 2. Three.", "One. [-Two.][+2.] Three."), ("- It opens.", "  - It opens.", "[-- ][+  - ]It opens."),
                              ("1. It opens.", "2. It opens.", "[-1. ][+2. ]It opens."), ("\u4e00\u3002\u4e8c\u3002", "\u4e00\u3002\u4e09\u3002", "\u4e00\u3002[-\u4e8c\u3002][+\u4e09\u3002]"),
                              ("It opens.", "It opens. Always.", "It opens.[+ Always.]"), ("> + Is it? Yes.", "* Is it? No.", "[-> + ][+* ]Is it? [-Yes.][+No.]"),
                              ("2) Go! Now.", "Go! Soon.", "[-2) ]Go! [-Now.][+Soon.]"), ("a\tb", "a  b", "[-a\tb][+a  b]"), ("\u4e00\uff01\u4e8c\uff1f\u4e09", "\u4e00\uff01\u56db\uff1f\u4e09", "\u4e00\uff01[-\u4e8c\uff1f][+\u56db\uff1f]\u4e09")):
            self.assertEqual(drawn(compare(old, new)), [one])
        self.assertEqual(drawn(compare("1. a\n2. b", "1. new\n2. a\n3. b")), ["[+1. new]", "[-1. ][+2. ]a", "[-2. ][+3. ]b"])
        self.assertEqual(drawn(compare("One. Two. ---", "Three. Four. ---")), ["[-One. Two. ---]", "[+Three. Four. ---]"], "neither blanks nor marks make them one")

    def test_new_words_are_never_put_into_another_line(self):
        self.assertEqual(drawn(compare("- Not needed now: colours. It is blue.\n- It never deletes a file.", "- Not needed now: colours. It deletes no file.\n- It prints.")),
                         ["- Not needed now: colours. [-It is blue.][+It deletes no file.]", "[-- It never deletes a file.]", "[+- It prints.]"])

    def test_an_empty_line_is_a_line(self):
        self.assertEqual(compare("Not needed now:\n- Colours.\n\nIt never deletes.", "Not needed now:\n- Colours.\nIt never deletes.").says, (ONLY_BLANKS,))
        self.assertEqual(drawn(compare("a\n\nb", "a\nb")), ["a", "[-]", "b"])
        self.assertEqual(drawn(compare("a\nb", "a\n \nb")), ["a", "[+]", "b"])

    def test_nothing_changes(self):
        for after in (ORDER, ORDER.replace("\n", "\r\n"), ORDER.replace("\n", "\r"), "\n \n" + ORDER + "\n\n", ORDER.replace("list.", "list.  \t")):
            change = compare(ORDER, after)
            self.assertEqual((change.says, near(change), text(change.rows, OUT)), ((SAME,), "", ORDER[:-1].split("\n")))
        self.assertEqual(compare("", " \n"), Changes((SAME,)))

    def test_what_nobody_can_see_is_a_difference_too(self):
        for before, after in (("It opens.", "It op\u200bens."), ("It opens.", "It\u00a0opens."), ("a.  b", "a. b"), ("- a", " - a"), ("a", "a\u3000"), ("a", "a\x0b")):
            with self.subTest(after):
                change = compare(before, after)
                self.assertEqual((text(change.rows, IN), text(change.rows, OUT)), ([before], [after]))


class Far(unittest.TestCase):
    def test_all_that_stands_under_the_heading_of_a_change_is_near_with_the_headings_above_it(self):
        order = "# T\n## A\na\n### B\nb\n### C\nc\n## D\nd"
        for old, new, shown in (("\nc", "\nx", "# T|## A|### C|[-c]|[+x]"), ("\na", "\nx", "# T|## A|[-a]|[+x]|### B|b|### C|c"), ("\nd", "", "# T|## D|[-d]"),
                                ("### B", "### Y", "# T|## A|a|[-### B]|[+### Y]|b"), ("## A", "## Y", "# T|[-## A]|[+## Y]|a|### B|b|### C|c"),
                                ("### C", "## C", "# T|## A|### B|b|[-### C]|[+## C]|c"), ("### C\n", "", "# T|## A|### B|b|[-### C]|c"),
                                ("### C", "## Y\n### C", "# T|## A|### B|b|[+## Y]|### C|c"), ("# T\n", "", "|".join(["[-# T]", *order.split("\n")[1:]])),
                                ("### B\nb", "x", "# T|## A|a|[-### B]|[-b]|[+x]|### C|c"), ("## A", "x\n## A", "# T|[+x]|## A|a|### B|b|### C|c|## D|d"),
                                ("### B\n", "", "# T|## A|a|[-### B]|b|### C|c")):
            with self.subTest(f"{old!r} -> {new!r}"):
                self.assertEqual(near(compare(order, order.replace(old, new, 1))), shown.replace("|", "\n"))

    def test_an_empty_line_that_stays_moves_nothing(self):
        self.assertEqual(drawn(compare("Why.\n## A\na\n\n## B\nb", "Why.\n\n## B\nb")), ["Why.", "[-## A]", "[-a]", "", ".## B", ".b"])

    def test_words_above_a_criterion_can_mean_that_it_is_not_needed(self):
        """So a person sees both, however far apart they are in their part."""
        many = "\n\n".join(f"Rule {n}." for n in range(20))
        for old, new in (("Must:", "Not needed now:"), ("**Must**", "**Not needed now**"), ("Must\n---", "Not needed now\n---"), ("", "Of these, only the last is needed now.\n")):
            before, after = (f"## Done when\n{x}\n\n### For files\n\n{many}\n{KEEPS}\n\n{x}\n\n## Line\nx" for x in (old, new))
            with self.subTest(new):
                self.assertIn(KEEPS, near(compare(before, after)).split("\n"))

    def test_a_heading_in_code_ends_no_part(self):
        for not_one in ("```\n## Files\n```", "````\n```\n## Files\n````", "~~~\n```\n## Files\n~~~", "```sh\n```sh\n## Files\n```", "~~~ a `b`\n## Files\n~~~"):
            order = f"## Done when\na\n\n{not_one}\n{KEEPS}"
            with self.subTest(not_one):
                self.assertIn(KEEPS, near(compare(order, order.replace("\na\n", "\nb\n"))).split("\n"))
        for one in ("## Files", "# Files", "##", "##\tFiles", "```\nx\n```\n## Files", "``` a `b`\n## Files", "```\nx\n````\n## Files", "`a`\n~~\n## Files"):
            order = f"## Done when\na\n\n{one}\n{KEEPS}"
            with self.subTest(one):
                self.assertNotIn(KEEPS, near(compare(order, order.replace("\na\n", "\nb\n"))).split("\n"))

    def test_where_it_is_open_what_stands_under_what_nothing_is_far(self):
        """Such as a heading that may belong to a list, or that stands inside of a comment."""
        changed = ORDER.replace("- It prints.", "- It sings.")
        for open_ in ("  ## Files", "> ## Files", "- ## Files", "1. ## Files", "##Files", "Files\n---", "Files\n=", "Files\n===", "- a\n  -", "> Files\n> ---", "- a\n  ```\n  b\n  ```", "> ~~~\n> b\n> ~~~",
                      "\t```\n\tb", "```\nb\n      ```\n```", "<!--\n## Files\n-->", "- <details>", "</details>", " <!-- a -->", "> <?a", "$$\n## Files\n$$", "+ # Files", "[a]: /b", "[a\nb]: /c", "So.[^1]", "[^1]: So.", "\ufeffa"):
            for before, after in ((f"{ORDER}\n{open_}", f"{changed}\n{open_}"), (ORDER, f"{changed}\n{open_}"), (f"{ORDER}\n{open_}", changed)):
                with self.subTest(open=open_, before=before, after=after):
                    self.assertNotIn(True, [x.far for x in compare(before, after).rows])
        for clear in ("#12 is done.", "- #12 is done.", "\n---", "\n***", "-> so", "a < b", "- `<a>` is a tag", "<3", "| a |\n|---|\n| b |", "It costs $5.", "- [ ] a", "a - b", "```\nb\n```", "- a\n- - b"):
            with self.subTest(clear=clear):
                self.assertIn(".- Colours.", drawn(compare(f"{ORDER}\n{clear}", f"{changed}\n{clear}")))

    def test_a_mark_that_can_reach_over_a_heading_leaves_nothing_far(self):
        for mark in ("```", "- ~~~sh", "<!-- a", "It is <s>so.", "</details>", "<?", "$$", "[a](b '<x", "[a]: /b", "[^1]: So.", "So.[^1]"):
            for before, after in ((ORDER, f"{ORDER}{mark}\n"), (f"{ORDER}{mark}\n", ORDER), (ORDER, ORDER.replace("## Done when", f"## Done when {mark}"))):
                with self.subTest(before=before, after=after):
                    change = compare(before, after)
                    self.assertEqual((change.says, any(x.far for x in change.rows)), ((REACHES,), False))

    def test_a_tag_beside_a_change_leaves_nothing_far(self):
        """It sleeps between backticks, and what changes above it can wake it. On GitHub it then folds all that follows, or strikes it out."""
        for before, after in (("The page keeps the text\nin a `<details>` part.", "The page keeps ` the text\nin a `<details>` part."),
                              ("One ` sign.\n\nIt has a `<s>` part.", "One ` sign.\nIt has a `<s>` part."), ("See:\n\n    run <details> now", "- See:\n\n    run <details> now"),
                              ("a\n\n### b\nIt has a `<!--` in it.", "x\n\n### b\nIt has a `<!--` in it.")):
            with self.subTest(after):
                self.assertNotIn(True, [x.far for x in compare(f"## Notes\n{before}\n\n{ORDER}", f"## Notes\n{after}\n\n{ORDER}").rows])
        order = f"## Notes\nIt has a `<details>` part.\n\n{ORDER}"
        self.assertIn(".It has a `<details>` part.", drawn(compare(order, order.replace("- It prints.", "- It sings."))), "nothing wakes one that is far")

    def test_marks_that_end_with_their_line_or_their_paragraph_are_no_reason(self):
        for words in ("#12 is done.", "Run `sia x`.", "If a < b, it stops.", "It takes 1~3 days.", "~~It is so.~~", "[A link](https://example.com).", "| a | b |", "It costs $5.", "One ` here.", "**So.**", "a -->", "a ?>", "]]>"):
            with self.subTest(words):
                change = compare(ORDER, ORDER + words)
                self.assertEqual((change.says, near(change)), ((), f"## Not included\n- Colours.\n[+{words}]"))

    def test_the_draft_that_ends_a_proposal_is_data_and_belongs_to_no_part(self):
        for heading in DRAFT_HEADINGS:
            order = f"Serves: B1.1\n\n{ORDER}\n{heading}\n```json\n{{\"a\": 1}}\n```"
            self.assertNotIn("json", near(compare(order, order.replace("B1.1", "B1.2"))))
            self.assertIn("[-{\"a\": 1}]", near(compare(order, order.replace("1}", "2}"))))
            noted = f"{order}\n\n## Note from the approval\n\nNever delete a file."
            shown = near(compare(noted, noted.replace("B1.1", "B1.2")))
            self.assertTrue("json" not in shown and shown.endswith("- Colours.\n\n## Note from the approval\n\nNever delete a file."), shown)


class Whole(unittest.TestCase):
    def test_both_texts_come_out_of_it_again_and_what_is_far_stands_under_the_same_words_in_both(self):
        dice = random.Random(7)
        lines = ["", "", "a.", "- a.", "b. c.", "1. a.", "2. a.", "c. a. b.", "> a.", "\u3002x\u3002y", "\ta", "```", "~~~", "---", "<s>", "  ## f", "- # e", "# g", "## h", "## i", "### j", "### k"]

        def above(text: list[str], heading: str) -> list[tuple]:
            """Each line with all that is said of it: for each heading above it, that and the text right under it. The text before the first is said of all."""
            parts, code = [[]], ""
            for line in filter(None, text):
                level = 0 if code or not (found := re.match(heading, line)) else len(found[1])
                code = "" if line == code else code or (line if line in ("```", "~~~") else "")
                parts += [[]] if level else []
                parts[-1].append((level, line))
            path, out = [], [(tuple(parts[0]), line) for _, line in parts[0]]
            for part in parts[1:]:
                path = [*(x for x in path if x[0][0] < part[0][0]), part]
                out += [(*map(tuple, (parts[0], *path)), line) for _, line in part]
            return out
        for _ in range(20_000):
            old = dice.choices(lines[:dice.choice((11, 11, len(lines)))] + lines[-5:], k=dice.randint(1, 14))
            new = list(old)
            for _ in range(dice.randint(0, 3)):
                at = dice.randint(0, len(new))
                new[at:at + dice.randint(0, 2)] = dice.choices(lines[:dice.choice((11, 11, len(lines)))] + lines[-5:], k=dice.randint(0, 2)) if dice.random() < .7 else dice.sample(new, min(len(new), 2))
            change = compare("\n".join(old), "\r\n".join(new))
            was, now = text(change.rows, IN), text(change.rows, OUT)
            self.assertEqual(("\n".join(was), "\n".join(now)), ("\n".join(old).strip("\n"), "\n".join(new).strip("\n")))
            self.assertTrue(all(row.stays for row in change.rows if row.far))
            for heading in ("(#+)", "[ \\t>*+-]*(#+)"):  # as this module reads one, and as somebody could
                far = [[x for x, row in zip(above(some, heading), (r for r in change.rows if r.text(but))) if row.far] for some, but in ((was, IN), (now, OUT))]
                self.assertEqual(far[0], far[1], (old, new))

    def test_no_text_that_github_takes_holds_up_the_inbox(self):
        """The page asks for the inbox every few seconds and gives up after a minute."""
        size = 65_536
        texts = [some * (size // len(some)) for some in (" ", "\t", "`", "~", "#", "-", ">", "> ", "- ", "1. ", ". ", "a. ", "<", "\r", "\n", "a\n", "a\n-\n", "# a\n", "```\n", "\\`", "a\n===\n", "\u3002")]
        rare = "\n".join(f"line {n}.\n" for n in range(4000))
        for whole in (*texts, rare, "a. " * 24 + "\n" + ("b. " * 24 + "\n") * 800):
            started = time.perf_counter()
            for before, after in ((ORDER, whole), (whole, whole + "x"), (ORDER + whole, "x" + whole + ORDER), (whole[:size // 2], whole[:size // 2].replace("a", "b"))):
                change = compare(before, after)
                self.assertEqual("\n".join(text(change.rows, OUT)).split(), after.split())
            self.assertLess(time.perf_counter() - started, 15, repr(whole[:9]))
        lines, started = [chr(n) for n in (*range(0x4e00, 0x9fa0), *range(0xac00, 0xd000))], time.perf_counter()
        change = compare("\n".join(lines), "\n".join(x if n % 2 else "x" for n, x in enumerate(lines)))
        self.assertEqual(text(change.rows, IN), lines, "every other line changes, and no two are the same")
        self.assertLess(time.perf_counter() - started, 5)
        [out, in_] = [x for x in compare(rare, rare.replace("line 2000.", "line x.")).rows if not x.stays]
        self.assertEqual((out.text(IN), in_.text(OUT)), ("line 2000.", "line x."), "a long text is compared like a short one")


if __name__ == "__main__":
    unittest.main()
