"""#230：只用数据新建的领域“硬件方案”和 Line“硬件方案评审”：假智能体历史走通，sia lines 讲得出来。"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from sia import definition, domain, linedesign, lines, role, station
from sia.tests.test_second_line import art, replay, steps

ROOT = Path(__file__).resolve().parents[2]
DOM = "硬件方案"
FILE = ROOT / "sia" / "definitions" / "hardware-review.json"
PASS = {"verdict": "pass", "report": "器件均可采购", "artifacts": {"review": "通过"}}
FAIL = {"verdict": "fail", "report": "主控为单一来源器件，存在单点风险", "artifacts": {"review": "不通过"}}
DELIVERY = "# 交付汇总\n方案摘要\n器件清单：MCU-X\n未决问题：量产规模待确认"
HAPPY = {"clarify": [art(requirement="指标：功耗<1W")], "design": [art(design="框图v1")],
         "review": [PASS], "deliver": [art(delivery=DELIVERY)]}


def defn():
    return definition.load(str(FILE))


class HardwareLine(unittest.TestCase):
    def test_passes_and_names_the_deliverable(self):
        done, turns = replay(HAPPY, defn())
        self.assertEqual(steps(turns), ["clarify", "design", "review", "deliver"])
        self.assertTrue(done["ok"])
        self.assertIn(DELIVERY, done["summary"])
        self.assertEqual(defn().deliverable, "deliver")

    def test_review_rejects_once_then_passes(self):
        done, turns = replay({**HAPPY, "review": [FAIL, PASS], "design": [art(design="框图v1"), art(design="框图v2")]}, defn())
        self.assertEqual(steps(turns), ["clarify", "design", "review", "design", "review", "deliver"])
        self.assertIn("单点风险", turns[3][2])
        self.assertTrue(done["ok"])

    def test_over_the_limit_ends_not_passed(self):
        done, turns = replay({**HAPPY, "review": [FAIL]}, defn())
        self.assertEqual(steps(turns).count("design"), 3)
        self.assertNotIn("deliver", steps(turns))
        self.assertFalse(done["ok"])
        self.assertIn("退回上限", done["summary"])

    def test_stations_are_reused_and_line_requirements_reach_prompts(self):
        d = defn()
        self.assertEqual([n.station for n in d.nodes],
                         ["requirement-clarify", "solution-design", "review", "delivery-summary"])
        self.assertEqual(set(station.default_library()) >= {n.station for n in d.nodes}, True)
        _, turns = replay(HAPPY, d)
        by = {t[1]: t[2] for t in turns}
        self.assertIn("单点风险", by["review"])  # 这条 Line 加的要求
        self.assertIn("可采购", by["review"])  # 角色定义
        self.assertIn("功耗预算", by["clarify"])

    def test_roles_are_wired(self):
        roles = role.load(str(FILE.with_name("hardware-review.roles.json")))
        self.assertEqual(role.missing_roles(defn(), roles), [])
        self.assertEqual(len(roles), 4)


class HardwareDomain(unittest.TestCase):
    def test_domain_resolves_and_entry_runs(self):
        self.assertEqual(domain.line_path(DOM, "hardware-review"), FILE)
        # 数据领域不带 brief：文件里不能留运行时不会用的死字段
        self.assertNotIn("brief", json.loads((ROOT / "sia" / "domains" / "hardware-design.json").read_text(encoding="utf-8")))
        r = subprocess.run([sys.executable, "-m", "sia.orchestrate", "--domain", DOM, "--line", "hardware-review"],
                           input=json.dumps({"request": "做个传感器节点", "history": []}),
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["next"]["step"], "clarify")

    def test_sia_lines_explains_it_under_the_domain(self):
        text = lines.render_all()
        a, b = text.index(f"【领域：{DOM}】"), text.index("\nhardware-review（")
        self.assertLess(a, b)
        self.assertLess(b, text.index("【Station 库】"))
        one, code = lines.render_one("hardware-review")
        self.assertEqual(code, 0, one)
        self.assertIn("硬件方案评审", one)

    def test_designer_check_only_complains_about_known_frictions(self):
        # docs/research/line-designer-friction.md：check 现在认 deliverable；
        # 只剩“角色文件已接入运行时、节点没写 brief”这一类，且不再有别的问题。
        text, _ = linedesign.check(str(FILE))
        self.assertNotIn("不是认识的键", text)
        self.assertEqual(text.count("没写 brief"), 4)
        self.assertIn("有 4 个问题", text)

    def test_default_domain_untouched(self):
        self.assertEqual(list(domain.get(domain.NAME).lines()), ["default"])


if __name__ == "__main__":
    unittest.main()
