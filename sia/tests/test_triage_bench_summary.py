"""Triage benchmark summary: the total matches the count in the three data parts, and the per-case table agrees with every summary number.
A line that starts with "| #" and does not parse raises an error instead of being dropped silently."""
import datetime as dt
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BENCH = ROOT / "sia" / "tests" / "triage_bench"
RESEARCH = ROOT / "docs" / "research"
SUMMARY = RESEARCH / "triage-bench-summary.md"

ORIG = ("一致", "不一致", "上交", "缺材料")
CLS5 = ("说明没写清", "规则缺口", "真实决定与规则不符", "材料仍不够", "记录口径")
REC = "记录口径"
ROW = re.compile(
    r"^\| #(\d+) \| ([123]) \| (批准|不批准|上交|缺材料) \| (true|false) \| (\w+/\w+) \| (做|不做) \| "
    r"(一致|不一致|上交|缺材料) \| (说明没写清|规则缺口|真实决定与规则不符|材料仍不够|记录口径|—) \| "
    r"(是|否) \| (受影响|—) \| ([^|]+) \|$"
)


def _parts():
    out = {}
    for p in (1, 2, 3):
        for c in json.loads((BENCH / ("part-%d.json" % p)).read_text(encoding="utf-8")):
            assert c["issue"] not in out, "单号重复：#%d" % c["issue"]
            out[c["issue"]] = (p, c)
    return out


def _items():
    items = {}
    for line in (BENCH / "items-3.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"#(\d+) .* \| 建 (\S+) \| 关 (\S*)\s*$", line)
        if m:
            items[int(m.group(1))] = dt.datetime.strptime("2026-" + m.group(2), "%Y-%m-%dT%H:%M")
    return items


def _rows():
    """Per-case table. Every line that starts with "| #" must be recognised; one that is not raises an error instead of being dropped silently."""
    rows = {}
    for no, line in enumerate(SUMMARY.read_text(encoding="utf-8").splitlines(), 1):
        if not line.startswith("| #"):
            continue
        m = ROW.match(line)
        if not m:
            raise AssertionError("第 %d 行以“| #”开头却解析不了：%s" % (no, line[:80]))
        g = m.groups()
        n = int(g[0])
        if n in rows:
            raise AssertionError("逐条表里单号重复：#%d" % n)
        rows[n] = dict(n=n, p=int(g[1]), kind=g[2], ap=g[3] == "true", state=g[4], do=g[5], orig=g[6],
                       new=g[7], contam=g[8] == "是", aff=g[9] == "受影响", why=g[10])
    return rows


def _num(label):
    """A summary line "- label: N" must appear exactly once."""
    hits = re.findall(r"^- %s：(\d+)$" % re.escape(label), SUMMARY.read_text(encoding="utf-8"), re.M)
    assert len(hits) == 1, "汇总行“- %s：N”应恰有一行，实有 %d 行" % (label, len(hits))
    return int(hits[0])


def _kind(report_row):
    m = re.search(r"决定：([^<]*)", report_row)
    assert m, "原报告这一行没有“决定：”：%s" % report_row[:60]
    d = m.group(1).strip()
    if d.startswith(("不批准", "并入", "先观察")):
        return "不批准"
    if d.startswith("批准"):
        return "批准"
    if d.startswith("上交给人"):
        return "上交"
    if d.startswith("缺材料"):
        return "缺材料"
    raise AssertionError("认不出的决定种类：" + d)


def _report_kinds(p):
    """Decision kind and original class for each item number in the first table of the original report; take only the first line per number (later tables list causes)."""
    out = {}
    for line in (RESEARCH / ("triage-bench-%d.md" % p)).read_text(encoding="utf-8").splitlines():
        m = re.match(r"\| #?(\d+) \| (.*)$", line)
        if m and int(m.group(1)) not in out:
            cells = re.sub(r" \|$", "", m.group(2)).split(" | ")
            out[int(m.group(1))] = (_kind(cells[0]), cells[2])
    return out


class TriageBenchSummary(unittest.TestCase):
    def test_total_matches_three_data_files(self):
        parts = _parts()
        self.assertEqual(len(parts), 87)
        self.assertEqual(_num("总数"), len(parts))
        self.assertEqual(set(_rows()), set(parts))

    def test_unparseable_row_is_an_error_not_dropped(self):
        # feed a bad row to confirm the parser raises instead of skipping it
        bad = "| #999 | 1 | 批准 | maybe | CLOSED/COMPLETED | 做 | 一致 | — | 否 | — | x |"
        self.assertIsNone(ROW.match(bad))
        text = SUMMARY.read_text(encoding="utf-8") + "\n" + bad + "\n"
        original = Path.read_text
        try:
            Path.read_text = lambda self, *a, **k: text if self == SUMMARY else original(self, *a, **k)
            with self.assertRaises(AssertionError):
                _rows()
        finally:
            Path.read_text = original

    def test_rows_match_truth_and_original_reports(self):
        parts, rows = _parts(), _rows()
        kinds = {}
        for p in (1, 2, 3):
            kinds.update({n: v for n, v in _report_kinds(p).items() if parts[n][0] == p})
        for n, r in rows.items():
            p, c = parts[n]
            self.assertEqual(r["p"], p, n)
            self.assertEqual(r["ap"], c["truth"]["approved"], n)
            self.assertEqual(r["state"], c["truth"]["state"] + "/" + (c["truth"]["state_reason"] or "无"), n)
            kind, rep_cls = kinds[n]
            self.assertEqual(r["kind"], kind, "#%d 的决定种类与原报告不符" % n)
            if kind in ("上交", "缺材料"):
                expected = kind
            else:
                expected = "一致" if (kind == "批准") == r["ap"] else "不一致"
            self.assertEqual(r["orig"], expected, "#%d 的原归类与口径不符" % n)
            self.assertEqual(rep_cls, expected, "#%d 的原归类与原报告不符" % n)

    def test_reclassification_only_for_disagreements(self):
        for n, r in _rows().items():
            if r["orig"] == "不一致":
                self.assertIn(r["new"], CLS5, n)
                self.assertEqual(r["do"], "做" if (r["ap"] or r["new"] == REC) else "不做", n)
            else:
                self.assertEqual(r["new"], "—", "#%d 不是不一致，不该重新归类" % n)
                self.assertEqual(r["do"], "做" if r["ap"] else "不做", n)

    def test_record_caliber_rests_on_state_or_related_tickets(self):
        parts, items = _parts(), _items()
        for n, r in _rows().items():
            if r["new"] != REC:
                continue
            c = parts[n][1]
            self.assertFalse(r["ap"], "#%d 记录口径只能用于记录“没批”的" % n)
            refs = {int(x) for x in re.findall(r"#(\d+)", r["why"])} - {n}
            self.assertTrue(c["truth"]["state_reason"] == "COMPLETED" or refs,
                            "#%d 判记录口径既不是 COMPLETED，也没引用别的单" % n)
            decided = dt.datetime.fromisoformat(c["decided_at"]).astimezone(dt.timezone.utc).replace(tzinfo=None)
            later = [k for k in refs if k in items and items[k] > decided]
            if later:
                self.assertIn("〔后见〕", r["why"], "#%d 依据里用了决定之后才建的 #%s，要标〔后见〕" % (n, later))

    def test_summary_numbers_match_table(self):
        rows = list(_rows().values())
        clean = [r for r in rows if not r["contam"]]

        def cnt(rs, k):
            return sum(1 for r in rs if r["orig"] == k)

        for k in ORIG:
            self.assertEqual(_num("全部" + k), cnt(rows, k), k)
            self.assertEqual(_num("剔除污染后" + k), cnt(clean, k), k)
        self.assertEqual(sum(_num("全部" + k) for k in ORIG), _num("总数"))
        self.assertEqual(_num("污染条数"), sum(1 for r in rows if r["contam"]))
        self.assertEqual(_num("不一致合计"), cnt(rows, "不一致"))
        for k in CLS5:
            self.assertEqual(_num("重新归类·" + k), sum(1 for r in rows if r["new"] == k), k)
        self.assertEqual(sum(_num("重新归类·" + k) for k in CLS5), _num("不一致合计"))

        def answered(rs, drop_rec):
            return [r for r in rs if r["orig"] in ("一致", "不一致") and not (drop_rec and r["new"] == REC)]

        for tag, rs in (("剔除污染和记录口径后", clean), ("剔除记录口径后", rows)):
            a = answered(rs, True)
            self.assertEqual(_num(tag + "答了的"), len(a), tag)
            self.assertEqual(_num(tag + "一致"), sum(1 for r in a if r["orig"] == "一致"), tag)

        bad_app = [r for r in rows if r["kind"] == "批准" and r["do"] == "不做"]
        bad_rej = [r for r in rows if r["kind"] == "不批准" and r["do"] == "做"]
        self.assertEqual(_num("批准了不该做的"), len(bad_app))
        self.assertEqual(_num("批准了不该做的（剔除污染）"), sum(1 for r in bad_app if not r["contam"]))
        self.assertEqual(_num("没批但该做的"), len(bad_rej))
        self.assertEqual(_num("没批但该做的（剔除污染）"), sum(1 for r in bad_rej if not r["contam"]))
        esc = [r for r in rows if r["orig"] in ("上交", "缺材料")]
        self.assertEqual(_num("上交加缺材料"), len(esc))
        self.assertEqual(_num("上交加缺材料（剔除污染）"), sum(1 for r in esc if not r["contam"]))

    def test_summary_by_part_table_matches_data(self):
        text = SUMMARY.read_text(encoding="utf-8")
        rows = list(_rows().values())
        for p in (1, 2, 3):
            m = re.search(r"^\| 第 %d 份 \| (\d+) \| (\d+) \| (\d+) \| (\d+) \| (\d+) \|$" % p, text, re.M)
            self.assertTrue(m, "总表缺第 %d 份一行" % p)
            rs = [r for r in rows if r["p"] == p]
            want = [len(rs)] + [sum(1 for r in rs if r["orig"] == k) for k in ORIG]
            self.assertEqual([int(x) for x in m.groups()], want, p)

    def test_contamination_list_names_real_examples(self):
        text = SUMMARY.read_text(encoding="utf-8")
        docs = (ROOT / "docs" / "agents" / "decision-policy.md").read_text(encoding="utf-8") + \
            (ROOT / "docs" / "agents" / "triage-role.md").read_text(encoding="utf-8")
        sec = text.split("## 二、")[1].split("## 三、")[0]
        listed = {int(x) for x in re.findall(r"^- #(\d+)（", sec, re.M)}
        self.assertEqual(listed, {r["n"] for r in _rows().values() if r["contam"]})
        for n in listed:
            self.assertRegex(docs, r"#%d(?!\d)" % n, "#%d 并没有在两份文档里出现" % n)

    def test_guessed_record_caliber_rows_say_close_reason_unknown(self):
        rows = _rows()
        for n in (89, 147, 150, 224, 108, 115):
            self.assertEqual(rows[n]["new"], REC, n)
            self.assertIn("关闭原因未知", rows[n]["why"], "#%d 靠“合并单已关”推测，要标关闭原因未知" % n)

    def test_sensitivity_for_guessed_record_caliber(self):
        text = SUMMARY.read_text(encoding="utf-8")
        rows = [r for r in _rows().values() if not r["contam"]]
        ans = [r for r in rows if r["orig"] in ("一致", "不一致") and r["new"] != REC]
        ok = sum(1 for r in ans if r["orig"] == "一致")
        moved = len(ans) + 6
        self.assertIn("%d/%d≈%d%%" % (ok, moved, round(100 * ok / moved)), text)

    def test_125_and_314_treated_alike(self):
        rows = _rows()
        self.assertEqual(rows[125]["new"], rows[314]["new"])
        text = SUMMARY.read_text(encoding="utf-8")
        self.assertNotIn("#125 与 #314 是被合并或并入别处", text)
        self.assertIn("合并单的结果未知", rows[314]["why"])

    def test_timezone_list_matches_rows_and_includes_185(self):
        text = SUMMARY.read_text(encoding="utf-8")
        sec = text.split("## 一、")[0]
        listed = set()
        for m in re.finditer(r"^   - 第 \d 份（(\d+) 条）：(.*)$", sec, re.M):
            ns = {int(x) for x in re.findall(r"#(\d+)", m.group(2))}
            self.assertEqual(len(ns), int(m.group(1)))
            listed |= ns
        self.assertIn(185, listed)
        self.assertEqual(listed, {r["n"] for r in _rows().values() if r["aff"]})
        self.assertIn("共 %d 条" % len(listed), sec)

    def test_each_original_report_points_to_summary(self):
        for p in (1, 2, 3):
            head = "\n".join((RESEARCH / ("triage-bench-%d.md" % p)).read_text(encoding="utf-8").splitlines()[:4])
            self.assertIn("triage-bench-summary.md", head, p)


if __name__ == "__main__":
    unittest.main()
