"""Order #1431 (B10.7): the agent-facing pages are in English.

Every page named by B10.7 is scanned for Chinese characters. The only Chinese
allowed is the explicit, minimal list of tokens a program or a rule reads, and
each occurrence must sit inside a code span or a paired quotation.
"""

from pathlib import Path
import re
import unittest

from sia.han import CJK

ROOT = Path(__file__).resolve().parents[2]

AGENT_PAGES = ("docs/agents", "GLOSSARY.md", "docs/order-format.md", "docs/target.md")

# Chinese tokens a program or a rule reads literally, by repository path.
ALLOWED = {
    # sia/workflow.py reads this Chinese phrase as one of two bug-fix body markers.
    "docs/agents/triage-labels.md": ["类型：修毛病"],
    # sia/order.py reads the goal reference form and the priority lead.
    "docs/agents/picking-work.md": ["选活 Run 自提：goal.md 第三节第 2 条", "（p1）"],
    # Rule G names the goal.md section heading literally so an agent finds it.
    "docs/agents/decision-policy.md": ["三、当前阶段的唯一优先"],
    # sia/order.py and sia/bootstrap_check.py read these literal signs/markers.
    "docs/order-format.md": [
        "选活 Run 自提：", "第N节第M条", "附录第M条", "作废",
        "只能靠真实运行满足的条件", "（p0）", "（p1）", "（p2）", "实测", "。",
    ],
    # sia/targets/*.json read these as legacy note-heading aliases.
    "docs/target.md": [
        "改了什么", "跑了什么", "没跑什么", "退回几次",
        "做了什么", "怎么试", "没做什么",
    ],
}


def pages():
    out = []
    for entry in AGENT_PAGES:
        top = ROOT / entry
        if top.is_dir():
            out.extend(sorted(top.glob("*.md")))
        else:
            out.append(top)
    return out


def relative(path):
    return path.relative_to(ROOT).as_posix()


def code_spans(line):
    """Inline Markdown code spans in one line, as (start, end) content ranges."""
    out = []
    pos = 0
    while True:
        opening = line.find("`", pos)
        if opening == -1:
            break
        run = 1
        while opening + run < len(line) and line[opening + run] == "`":
            run += 1
        close = line.find("`" * run, opening + run)
        if close == -1:
            break
        out.append((opening + run, close))
        pos = close + run
    return out


def _outside(position, spans):
    return not any(a <= position < b for a, b in spans)


def quote_spans(line, code):
    """Paired quotation ranges in one line, ignoring text inside code spans."""
    out = []
    for opening, closing in (('"', '"'), ("“", "”"), ("‘", "’")):
        start = None
        for i, ch in enumerate(line):
            if not _outside(i, code):
                continue
            if start is None and ch == opening:
                start = i
            elif start is not None and ch == closing:
                out.append((start + 1, i))
                start = None
    return out


def quoted_ranges(text):
    """Inline code spans and paired quotations as absolute (start, end) content ranges."""
    out = []
    offset = 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        code = code_spans(body)
        out.extend((offset + a, offset + b) for a, b in code)
        out.extend((offset + a, offset + b) for a, b in quote_spans(body, code))
        offset += len(line)
    return out


def allowed_coverage(text, allowed):
    """Character offsets of allowed tokens that appear inside quoted ranges."""
    ranges = quoted_ranges(text)
    covered = set()
    for token in allowed:
        for m in re.finditer(re.escape(token), text):
            if any(a <= m.start() and m.end() <= b for a, b in ranges):
                covered.update(range(m.start(), m.end()))
    return covered


def chinese_problems(text, allowed):
    """Faults for Chinese text outside the quoted allowed tokens."""
    covered = allowed_coverage(text, allowed)
    faults = []
    for m in CJK.finditer(text):
        if m.start() not in covered:
            line_no = text.count("\n", 0, m.start()) + 1
            faults.append(f"line {line_no} has Chinese outside the quoted allowed tokens: "
                          f"{text[m.start():m.start() + 20]!r}")
    return faults


def allowed_token_faults(text, allowed):
    """Faults for an allowed token missing from the page or appearing outside quotes."""
    ranges = quoted_ranges(text)
    faults = []
    for token in allowed:
        hits = list(re.finditer(re.escape(token), text))
        if not hits:
            faults.append(f"allowed token {token!r} is not present")
        for m in hits:
            if not any(a <= m.start() and m.end() <= b for a, b in ranges):
                line_no = text.count("\n", 0, m.start()) + 1
                faults.append(f"line {line_no} has allowed token {token!r} outside quotes")
    return faults


class AgentPagesAreEnglish(unittest.TestCase):
    def test_scans_every_page_named_by_b10_7(self):
        found = {relative(p) for p in pages()}
        expected = {relative(p) for p in sorted((ROOT / "docs/agents").glob("*.md"))}
        expected |= {"GLOSSARY.md", "docs/order-format.md", "docs/target.md"}
        self.assertEqual(found, expected)
        self.assertIn("docs/agents/decision-policy.md", found)
        self.assertIn("docs/agents/triage-role.md", found)

    def test_no_chinese_outside_the_quoted_program_tokens(self):
        for path in pages():
            rel = relative(path)
            text = path.read_text(encoding="utf-8")
            allowed = ALLOWED.get(rel, [])
            faults = chinese_problems(text, allowed) + allowed_token_faults(text, allowed)
            self.assertEqual(faults, [], f"{rel}: " + "; ".join(faults))

    def test_scanner_rejects_unquoted_and_unlisted_chinese(self):
        allowed = ["类型：修毛病"]
        for text, ok in (
            ('a plain 类型：修毛病 marker', False),
            ('a quoted "类型：修毛病" marker', True),
            ('a quoted `类型：修毛病` span', True),
            ('a quoted "其他中文" phrase', False),
            ('a quoted "“类型：修毛病”" heading', True),
            ('a quoted "类型：修毛病" marker then a plain 类型：修毛病 again', False),
        ):
            with self.subTest(text=text):
                self.assertEqual(chinese_problems(text, allowed) == [], ok)

    def test_every_allowed_token_is_present_quoted_and_live(self):
        for rel, tokens in ALLOWED.items():
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertTrue(tokens, rel)
            for token in tokens:
                self.assertTrue(CJK.search(token), f"allowed token has no Chinese: {token!r}")
                self.assertIn(token, text, f"{rel} no longer uses allowed token {token!r}; sync ALLOWED")
            self.assertEqual(allowed_token_faults(text, tokens), [], rel)

    def test_every_page_has_english_prose(self):
        for path in pages():
            text = path.read_text(encoding="utf-8")
            self.assertGreaterEqual(len(re.findall(r"[A-Za-z]{2,}", text)), 20, relative(path))


if __name__ == "__main__":
    unittest.main()
