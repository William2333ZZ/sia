"""docs/bootstrap-acceptance.md：条件编号不重复，B1 到 B9 九个大组各 3–6 个条件，每组最后一个是端到端。"""

from collections import Counter
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "docs" / "bootstrap-acceptance.md").read_text(encoding="utf-8")
ITEM = re.compile(r"^- \*\*(B(\d)\.(\d+)) ", re.MULTILINE)
GROUPS = list(range(1, 10))  # B1 到 B9
NEW_GROUPS = (5, 6, 7, 8, 9)  # #737 照主人 GOAL.md 新增的大组
# #737：改动前 B1.1 到 B4.7 共 31 个条件的标题（编号后到 ** 之前），逐字
OLD_TITLES = {
    "B1.1": "单个 Run 内空转会收尾。",
    "B1.2": "单个 Run 内连续请求技能超过 `MAX_SKILL_REQUESTS` 次会收尾。",
    "B1.3": "跨 Run 连续失败 5 次后不再派活。",
    "B1.4": "暂停后人能一步恢复，恢复前不会自己重新开跑。",
    "B1.5": "额度用尽时自己等，恢复后接着做。",
    "B1.6": "端到端：无人干预下，真实遇到一次停下的情形并自己恢复。",
    "B1.7": "仓库内可满足：bootstrap-check 的汇总行把三类分开计数，并给总数。",
    "B2.1": "分诊规则成文，案例与规则编号对得上。",
    "B2.2": "作废：有读后续单就给结论的程序入口。",
    "B2.3": "每次分诊都在工作项上留带规则编号和一句理由的评论。",
    "B2.4": "只有例外才上交人，上交的单写明例外类别。",
    "B2.5": "作废：端到端（旧）。",
    "B2.6": "内核有分诊 Agent，三档可配；“只给建议”档下每一项都留记录。",
    "B2.7": "真实材料下的分诊基准一致率有记录。",
    "B2.8": "端到端：无人干预下，SIA 自己提出一张后续单、自己分诊、并让它做成换上。",
    "B2.9": "仓库内可满足：带来源 Run 状态的“Run 中途提问”分诊基准有记录。",
    "B2.10": "仓库内可满足：提问类分诊的角色说明补齐缺口后，再盲做一轮，独立答对高于上一轮。",
    "B3.1": "选活的规矩成文，条款可编号引用。",
    "B3.2": "草稿可用命令判可派。",
    "B3.3": "有空位且队列为空时，会自己开选活 Run。",
    "B3.4": "选活产出的草稿全部过 `judge`，每次最多 3 张，每张写明服务四条中的哪一条。",
    "B3.5": "作废：端到端（旧）。",
    "B3.6": "每轮选活的记录留在内核里并递回下一轮。",
    "B3.7": "端到端：无人干预下，SIA 自己选出一件事，决定方批准后做成并换上，且该单写明它让某个 B 编号条件由不满足变为满足。",
    "B4.1": "内核变更由 SIA 的 Run 实现。",
    "B4.2": "内核变更换上前经过比普通变更更严的检查，检查有记录。",
    "B4.3": "换上的版本起不来或不再应答时会自动退回（goes back by itself when the switched-on version does not start or "
            "stops answering）。",  # #908: narrowed from 换上后出问题会自动退回。
    "B4.4": "作废：内核变更的批准仍由人给。",
    "B4.5": "作废：端到端（旧）。",
    "B4.6": "内核变更按当前档位批准，批准有记录。",
    "B4.7": "端到端：一次真实的内核变更走完全程，再做一次故意出问题的，被自动退回。",
}


def section(heading):
    """“## heading”这一节到下一个“## ”之前的文字。"""
    return TEXT.split("## " + heading, 1)[1].split("\n## ", 1)[0]


TOTAL_LINE = "47 个条件里满足 29 个（其中自动查出 9 个，清单记录 20 个）"  # #883: 25 -> 26 (B7.3); #901: 26 -> 29 (B4.3, B5.4, B8.2)


def conditions():
    """[(编号, 条号, 序号, 该条件所在行)]"""
    out = []
    for m in ITEM.finditer(TEXT):
        line = TEXT[m.start():].split("\n", 1)[0]
        out.append((m.group(1), int(m.group(2)), int(m.group(3)), line))
    return out


def live(items):
    """去掉标题里标了“作废”的条件（标题 = 编号后到 ** 之前）。"""
    return [c for c in items if "作废" not in c[3].split("**")[1] and "仓库内可满足" not in c[3].split("**")[1]]


def repo_satisfiable(items):
    return [c for c in items if "作废" not in c[3].split("**")[1] and "仓库内可满足" in c[3].split("**")[1]]


class BootstrapAcceptance(unittest.TestCase):
    def test_ids_unique(self):
        dup = [i for i, n in Counter(c[0] for c in conditions()).items() if n > 1]
        self.assertEqual(dup, [])

    def test_each_group_has_3_to_6(self):
        by = Counter(c[1] for c in live(conditions()))
        self.assertEqual(sorted(by), GROUPS)
        for g in GROUPS:
            self.assertGreaterEqual(by[g], 3, f"B{g}")
            self.assertLessEqual(by[g], 6, f"B{g}")

    def test_numbers_consecutive_and_last_is_end_to_end(self):
        for g in GROUPS:
            allitems = [c for c in conditions() if c[1] == g]
            self.assertEqual([c[2] for c in allitems], list(range(1, len(allitems) + 1)), f"B{g}")
            self.assertIn("端到端", live(allitems)[-1][3], f"B{g} 最后一个未作废条件")

    def test_old_conditions_untouched(self):
        """#737 新测试四：B1.1 到 B4.7 的编号和标题与改动前逐字相同，作废的仍是那五个。"""
        self.assertEqual(len(OLD_TITLES), 31)
        old = [(c[0], c[3].split("**")[1][len(c[0]) + 1:]) for c in conditions() if c[1] <= 4]
        self.assertEqual(old, list(OLD_TITLES.items()))
        void = sorted(c[0] for c in conditions() if "作废" in c[3].split("**")[1])
        self.assertEqual(void, ["B2.2", "B2.5", "B3.5", "B4.4", "B4.5"])
        # 新大组排在旧四组之后、“整体闭合”之前，没有插进旧条件中间
        self.assertLess(TEXT.index("- **B4.7 "), TEXT.index("## B5 "))
        self.assertLess(TEXT.index("- **B9.4 "), TEXT.index("## 整体闭合"))

    def test_new_groups(self):
        """#737 新测试五：B5 到 B9 五个大组的数量、编号、端到端、写法，和两个专节里的登记。"""
        real = section("只能靠真实运行满足的条件")
        repo = section("仓库内可满足、选活可以为它提单的条件").split("\n\n", 1)[0]
        for g in NEW_GROUPS:
            self.assertIn(f"\n## B{g} ", TEXT)
            allitems = [c for c in conditions() if c[1] == g]
            self.assertEqual([c[2] for c in allitems], list(range(1, len(allitems) + 1)), f"B{g}")
            alive = live(allitems)
            self.assertTrue(3 <= len(alive) <= 6, f"B{g}")
            self.assertIn("端到端", alive[-1][3].split("**")[1], f"B{g}")
            self.assertRegex(real, re.escape(alive[-1][0]) + r"(?!\d)")
            for cid, _, _, line in allitems:
                self.assertIn("现在：", line, cid)
                self.assertTrue("怎么查" in line or "认定" in line, cid)
                self.assertRegex(self.now(cid), r"^(满足|不满足|查不了)", cid)
            for cid, _, _, _ in repo_satisfiable(allitems):
                self.assertRegex(repo, re.escape(cid) + r"(?!\d)")
                self.assertNotRegex(real, re.escape(cid) + r"(?!\d)")
        # 只在端到端条件上才进“只能靠真实运行”一节：别的新条件不在里面
        new_real = {m for m in re.findall(r"B\d\.\d+", real) if int(m[1]) in NEW_GROUPS}
        self.assertEqual(new_real, {live([c for c in conditions() if c[1] == g])[-1][0] for g in NEW_GROUPS})

    def test_new_groups_claim_satisfied_only_with_repo_evidence(self):
        """新大组里写“满足”的条件：B7.1“怎么查”点名的仓库文件都在；内核一侧的只有带“决定方回填”标记才许写满足（#747）。"""
        satisfied = [c for c in conditions() if c[1] in NEW_GROUPS and self.now(c[0]).startswith("满足")]
        self.assertEqual([c[0] for c in satisfied],
                         ["B5.2", "B5.4", "B6.1", "B6.2", "B7.1", "B7.2", "B7.3", "B8.1", "B8.2"])
        for cid in ("B5.4", "B8.2"):
            self.assertIn("copied it from the Order word for word", self.now(cid), cid)
        for cid in ("B5.2", "B6.1", "B6.2", "B7.2", "B8.1"):
            self.assertIn("决定方回填", self.now(cid), cid)
        self.assertIn("read from the Kernel records by the decision-maker", self.now("B7.3"))
        line = next(c[3] for c in satisfied if c[0] == "B7.1")
        for rel in ("sia/kickoff.py", "sia/tests/test_kickoff.py", "sia/tests/test_pstack_default_line.py",
                    "docs/adr/1005-pstack-in-default-line.md"):
            self.assertIn(f"`{rel}`", line)
            self.assertTrue((ROOT / rel).exists(), rel)
        kickoff = (ROOT / "sia" / "kickoff.py").read_text(encoding="utf-8")
        for name in ("BUILDER_HEAD", "BUILDER_REPRO", "REVIEWER_HEAD"):
            self.assertIn(f"`{name}`", line)
            self.assertIn(name, kickoff)

    def test_mapping_paragraph(self):
        """#737 新测试六：“对应关系”一段写明第 1 到 6 条各对应哪些大组，B3、B4 不单独对应。"""
        para = next(ln for ln in TEXT.splitlines() if ln.startswith("**对应关系**"))
        want = {1: ["B1", "B5"], 2: ["B2"], 3: ["B6"], 4: ["B7"], 5: ["B8"], 6: ["B9"]}
        for n, groups in want.items():
            m = re.search(rf"第 {n} 条：((?:B\d)(?:、B\d)*)", para)
            self.assertIsNotNone(m, n)
            self.assertEqual(m.group(1).split("、"), groups, n)
        for g in GROUPS:
            self.assertRegex(para, rf"B{g}(?![\d.])")
        self.assertIn("B3（自己选下一件事）、B4（自己改内核）不单独对应某一项优先", para)
        for part in ("It also improves itself the same way", "条件照旧有效", "B3.4 标题里的“四条”现在指第三节的各条"):
            self.assertIn(part, para)
        self.assertLess(TEXT.index("**对应关系**"), TEXT.index("## B1 "))

    def test_intro_and_overall_no_longer_say_four(self):
        head = TEXT[:TEXT.index("## B1 ")]
        self.assertIn("[目标](goal.md) 第三节的六条", head)
        self.assertNotIn("第三节的四条", TEXT)
        overall = section("整体闭合")
        self.assertFalse(overall.lstrip().startswith("四条"))
        first = overall.strip().split("\n", 1)[0]
        for g in GROUPS:
            self.assertIn(live([c for c in conditions() if c[1] == g])[-1][0], first)

    def test_bootstrap_check_lists_new_groups(self):
        """对真实清单跑 bootstrap-check 的检查函数：列出 B5 到 B9 的每个条件，没有检查函数的照旧报查不了。"""
        from sia import bootstrap_check as bc
        out, code = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT, True)
        self.assertEqual(code, 1)
        data = json.loads(out)
        got = {r["id"]: r for r in data["conditions"]}
        for cid, g, _, _ in conditions():
            if g not in NEW_GROUPS:
                continue
            self.assertNotIn(cid, bc.CHECKS)
            self.assertEqual(got[cid]["status"], bc.UNKNOWN, cid)
            self.assertIn("还没有自动检查", got[cid]["note"], cid)
            self.assertEqual(got[cid]["recorded_ok"], cid in ("B5.2", "B5.4", "B6.1", "B6.2", "B7.1", "B7.2", "B7.3", "B8.1", "B8.2"), cid)
        self.assertIn("清单记录的“现在”是：满足（清单记录，非自动检查）", got["B7.1"]["note"])
        for g in NEW_GROUPS:
            step = data["steps"][f"B{g}"]
            self.assertEqual(step["共"], len([c for c in conditions() if c[1] == g]))
            self.assertEqual(step["自动查出满足"], 0)
            self.assertEqual(step["清单记录满足"], {5: 2, 6: 2, 7: 3, 8: 2, 9: 0}[g])
        text, code = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT)
        self.assertEqual(code, 1)
        for cid, g, _, _ in conditions():
            if g in NEW_GROUPS:
                self.assertIn(f"\n{cid}：查不了——", text)

    def test_void_conditions_skipped(self):
        mk = lambda n, t: (f"B1.{n}", 1, n, f"- **B1.{n} {t}** 正文")
        items = [mk(1, "a"), mk(2, "端到端 x"), mk(3, "作废：旧条件")]
        self.assertEqual([c[0] for c in live(items)], ["B1.1", "B1.2"])
        self.assertIn("端到端", live(items)[-1][3])
        many = [mk(i, "作废：x") for i in range(1, 7)] + [mk(7, "端到端")]
        self.assertEqual([c[0] for c in live(many)], ["B1.7"])

    def test_every_condition_has_how_and_status(self):
        for cid, _, _, line in conditions():
            self.assertIn("现在：", line, cid)
            self.assertTrue("怎么查" in line or "认定" in line, cid)

    def test_numbering_rule_stated_and_b4_approval_rewritten(self):
        self.assertIn("先把原端到端条件标作废", TEXT)
        self.assertIn("由决定方在仓库之外核对并把结果回填", TEXT)
        self.assertNotIn("decision-policy.md 不存在", TEXT)
        void = {c[0] for c in conditions()} - {c[0] for c in live(conditions())}
        self.assertIn("B4.4", void)
        self.assertIn("B4.5", void)
        b46 = [c[3] for c in conditions() if c[0] == "B4.6"][0]
        for k in ("三档", "哪一档", "哪个指纹", "永不可自改清单"):
            self.assertIn(k, b46)
        b47 = [c[3] for c in live(conditions()) if c[1] == 4][-1]
        self.assertIn("按当前档位批准", b47)
        self.assertNotIn("人批准", b47)

    def now(self, cid):
        line = [c[3] for c in conditions() if c[0] == cid][0]
        return line.rsplit("现在：", 1)[1]

    def test_backfill_2026_12_10(self):
        """#341 七：决定方回填的内核侧事实，逐条落到“现在”一栏。"""
        self.assertIn("2026-12-10", TEXT)
        self.assertIn("内核侧事实由决定方回填", TEXT)
        for cid in ("B1.3", "B1.4", "B1.5"):
            self.assertTrue(self.now(cid).startswith("满足"), cid)
            self.assertIn("tests/test_gates.py", self.now(cid), cid)
            self.assertIn("尚未", self.now(cid), cid)
        self.assertIn("seed-launch-10", self.now("B1.3"))
        self.assertIn("sia unpause", self.now("B1.4"))
        # #803：B4.1、B4.2、B4.3、B4.6 照第 529 次 Run 的记录改写了，挪到 test_backfill_run_529_*；B4.7 留着
        for cid in ("B1.6", "B2.8", "B4.7"):
            self.assertTrue(self.now(cid).startswith("不满足"), cid)
        for cid in ("B2.3", "B2.6", "B3.3", "B3.6"):
            self.assertTrue(self.now(cid).startswith("满足"), cid)
        self.assertTrue(self.now("B2.4").startswith("查不了"))
        # 每条回填过的条件都带日期
        for cid in ("B1.6", "B2.3", "B2.4", "B2.6", "B2.8", "B3.3", "B3.4", "B3.6", "B3.7",
                    "B4.7"):
            self.assertIn("2026-12-10", self.now(cid), cid)
        self.assertIn("第 164 次 Run", self.now("B3.3"))
        self.assertIn("sia triage", self.now("B2.6"))
        self.assertIn("放手", self.now("B2.8"))
        self.assertTrue(self.now("B3.4").startswith("满足"))
        self.assertTrue(self.now("B3.7").startswith("满足"))
        # 旧的“端到端”B3.5 已作废，选活记录是新编号 B3.6，端到端是 B3.7
        void = {c[0] for c in conditions()} - {c[0] for c in live(conditions())}
        self.assertIn("B3.5", void)
        self.assertIn("端到端", live([c for c in conditions() if c[1] == 3])[-1][3])

    # #747：决定方 2026-12-12 的 15 条回填答复。{编号: (状态词, 英文原文——去掉开头的编号，其余逐字)}
    # 其中 B6.1、B6.2、B6.3 三条后来被 seed-launch-57 的答复盖掉（#783），挪到下面的 BACKFILL_K57，这里剩 12 条。
    # B7.3 后来被决定方 2026-12-13 的答复盖掉（#814），挪到下面的 test_backfill_keeper_*，这里剩 11 条。
    # #883: B5.1 now leads with the 2026-12-14 record excerpts and moved to test_order_883_b51; 10 remain here.
    # #901: B5.4 and B8.2 are met from the Order's excerpts and moved to test_order_901_met; 8 remain here.
    BACKFILL_1212 = {
        "B5.2": ("满足", "satisfied for the dispatcher, with one real occurrence. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The dispatcher runs under the operating system's service manager (launchd, installed 2026-12-11). At 00:27:34 on 2026-12-12 the decision-maker killed the dispatcher process (kill -9, pid 8470) while it was idle; the service manager started a new one (pid 10375) within the same second, no person involved. Not yet shown: a kill while a Run is in progress followed by that Run carrying on by itself (covered by Kernel tests only)."),
        "B5.3": ("不满足", "not satisfied, not tested. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The service is a per-user launch agent: it starts at the owner's login, not at boot before login. No reboot has been exercised. Record as: starts by itself after reboot plus login (by design, unverified); starting with nobody logged in is not built."),
        "B7.2": ("满足", "satisfied for Claude Code instances. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The Kernel keeps its own read-only copy of pstack 0.15.51 and loads it into every Claude Code instance it starts, with a version and checksum check at start (Kernel change merged as SIA PR 718, in use since seed-launch-45). Codex and OpenCode instances do not load it."),
        "B8.1": ("满足", "satisfied in the Kernel, unused so far. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. Each registered project has an optional line field, set with: sia project line <project> <Line>; changing it touches only that project (Kernel change merged as SIA PR 723, Kernel tests). Neither registered project (console, harmony) has set one; both use the default."),
        "B8.3": ("查不了", "built and tested, not yet used for real. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The command is: sia project onboard. It registers the project, checks the repository is private, sets its queue and Line. It has not yet been run on a real new project followed by a real Order."),
        "B9.1": ("查不了", "delivered, not yet exercised by a person. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The console project delivered a Waiting-on-you panel (sia-console issue 82, merged 2026-12-11 as its PR 85) with a form that files an Order in a listed repository. It files the issue but does not approve it. No Order has yet been placed through it for real."),
        "B9.2": ("查不了", "delivered, not yet exercised by a person. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. Same panel: it lists what sia inbox shows and answers through sia answer, accept and reject. Tested with a fake sia only."),
        "B9.3": ("查不了", "delivered, not yet exercised by a person. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. Same panel: Stop, and Resume or Abandon per Run, through the sia command line. Tested with a fake sia only."),
    }

    B54_ANSWER_1212 = "built and tested, no real rollback in this period. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. The guard put seed-launch-45 and seed-launch-46 on probation and passed both; its record shows no trip. Automatic rollback is covered by Kernel tests (guard), but no real bad install has happened since the guard was installed, so there is no real occurrence to cite."
    B82_ANSWER_1212 = "built and tested, no real occurrence. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. A project Run takes the Line named in that project's registration (Kernel tests). No real Run has yet gone down a non-default Line named this way."
    B51_ANSWER_1212 = "partly. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: seed-launch-46. Since seed-launch-46 a Run stopped by a crash of its owner process, by the service manager stopping the dispatcher (SIGTERM), or by a failed GitHub or network step carries on by itself once the cause is gone, at most 3 times per Run (Kernel ADR-0033, Kernel tests). A stop by a person does NOT count and waits for a person: sia stop, Ctrl-C, a closed terminal, sia service uninstall, a guard stop or rollback. Not yet seen in a real run, so write: built and tested, no real occurrence recorded yet."

    def test_backfill_2026_12_12(self):
        """#747：决定方 2026-12-12 回填的 15 条，逐条落到“现在”一栏：状态词、日期、内核版本、英文原文。"""
        para = next(ln for ln in TEXT.splitlines() if ln.startswith("**回填（2026-12-12，内核 seed-launch-46）**"))
        self.assertLess(TEXT.index("**回填（2026-12-10，内核 seed-launch-12）**"), TEXT.index(para))
        self.assertLess(TEXT.index(para), TEXT.index("## B1 "))
        for part in ("B5.1 到 B5.4、B6.1 到 B6.3、B7.2、B7.3、B8.1 到 B8.3、B9.1 到 B9.3 共 15 条", "决定方在仓库外核对",
                     "只改各条件的“现在”", "“怎么查”和编号不动", "明说 satisfied 的写“满足”", "明说 not satisfied 的写“不满足”",
                     "仍写“查不了”", "缺的是真实发生的记录"):
            self.assertIn(part, para)
        self.assertEqual(len(self.BACKFILL_1212), 8)
        for cid, (word, original) in self.BACKFILL_1212.items():
            now = self.now(cid)
            self.assertRegex(now, rf"^{word}(?!了)[（：]", cid)
            self.assertIn("2026-12-12 决定方回填，内核 seed-launch-46", now, cid)
            self.assertIn("决定方答复原文：" + original, now, cid)
            self.assertTrue(now.endswith(original), cid)  # 原文后面不再接别的话
            self.assertNotIn("查不到", now, cid)
            if word == "查不了":  # 缺的是真实发生的记录，不是缺内核代码
                self.assertRegex(now, r"^查不了：缺的是[^（]*(记录)", cid)
                self.assertNotRegex(now, r"^查不了：缺内核", cid)
        self.assertEqual(sorted(c for c, (w, _) in self.BACKFILL_1212.items() if w == "满足"), ["B5.2", "B7.2", "B8.1"])
        self.assertEqual(sorted(c for c, (w, _) in self.BACKFILL_1212.items() if w == "不满足"),
                         ["B5.3"])
        # 任务单点名的固定片段
        for cid, piece in (("B5.2", "pid 10375"), ("B5.3", "per-user launch agent"),
                           ("B7.2", "pstack 0.15.51"),
                           ("B8.1", "sia project line"), ("B9.1", "Waiting-on-you panel")):
            self.assertIn(piece, self.now(cid), cid)
        # B5.1 写明哪些停下算在内；B6.2 写明三条 Line 是哪三条
        b51 = self.now("B5.1").split("决定方答复原文：", 1)[0]
        for part in ("进程崩溃", "SIGTERM", "GitHub 或网络步骤失败", "最多 3 次", "`sia stop`", "Ctrl-C", "关掉终端",
                     "`sia service uninstall`", "看护程序停下或退回", "不算，等人"):
            self.assertIn(part, b51)
        b62 = self.now("B6.2").split("决定方答复原文：", 1)[0]
        for part in ("SIA 自己的 Line", "项目 Line", "Kernel Line"):
            self.assertIn(part, b62)
        # 五条端到端条件这次没有回填
        for cid in ("B5.5", "B6.4", "B7.4", "B8.4", "B9.4"):
            self.assertTrue(self.now(cid).startswith("查不了"), cid)
            self.assertNotIn("2026-12-12", self.now(cid), cid)

    # #783：决定方关于 Kernel 重做的一句答复（目标仓库 3 号问题单下），逐字
    K57_ORIGINAL = "The Kernel redesign (priority 3) is complete and in use since seed-launch-57."
    BACKFILL_K57 = {"B6.1": "满足", "B6.2": "满足", "B6.3": "查不了"}
    K57_STALE = ("还没开始", "还没做", "还没有换上", "谈不上")

    def test_backfill_kernel_redesign_seed_launch_57(self):
        """#783：B6.1、B6.2、B6.3 按“重做已完成并在用”的答复回填；回填段的位置和要点；goal.md 附录第 3 节跟着改。"""
        for cid, word in self.BACKFILL_K57.items():
            now = self.now(cid)
            self.assertRegex(now, rf"^{word}(?!了)[（：]", cid)
            self.assertIn("2026-12-12 决定方回填，内核 seed-launch-57", now, cid)
            self.assertNotIn("seed-launch-46", now, cid)
            self.assertTrue(now.endswith("决定方答复原文：" + self.K57_ORIGINAL), cid)  # 原文后面不再接别的话
            for stale in self.K57_STALE:
                self.assertNotIn(stale, now, cid)
        for cid in ("B6.1", "B6.2"):
            self.assertTrue(self.now(cid).startswith("满足（"), cid)
        b63 = self.now("B6.3")
        self.assertTrue(b63.startswith("查不了：缺的是"))
        self.assertRegex(b63, r"^查不了：缺的是[^（]*复查记录")
        self.assertIn("重做已经换上", b63)
        # B6.4 was not part of this backfill; #901 rewrote it (test_order_901_part_shown_stays_unmet)
        self.assertTrue(self.now("B6.4").startswith("查不了："))
        # 新加的回填段：在 seed-launch-46 那一段之后、“## B1 ”之前
        lines = TEXT.splitlines()
        para = next(ln for ln in lines if ln.startswith("**回填（2026-12-12，内核 seed-launch-57）**"))
        old = next(ln for ln in lines if ln.startswith("**回填（2026-12-12，内核 seed-launch-46）**"))
        self.assertLess(TEXT.index(old), TEXT.index(para))
        self.assertLess(TEXT.index(para), TEXT.index("## B1 "))
        for part in ("B6.1、B6.2、B6.3 三条的“现在”", "目标仓库 3 号问题单", self.K57_ORIGINAL, "答复只有这一句，没有逐条细节",
                     "等决定方回填", "B6.4 这次没有回填"):
            self.assertIn(part, para)
        # seed-launch-46 那一段记的是当时那次回填，没有被改写
        self.assertIn("B5.1 到 B5.4、B6.1 到 B6.3、B7.2、B7.3、B8.1 到 B8.3、B9.1 到 B9.3 共 15 条", old)
        self.assertNotIn("seed-launch-57", old)
        # “把握”一段的括号里补上这两条和内核版本
        grasp = TEXT.split("现在能证实“满足”的只有", 1)[1].split("）", 1)[0]
        self.assertRegex(grasp, r"B6\.1、B6\.2 这两条[^；）]*seed-launch-57")
        # docs/goal.md 附录第 3 节
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        sec = goal.split("\n### 3. Kernel 重做\n", 1)[1].split("\n### ", 1)[0]
        self.assertIn(self.K57_ORIGINAL, sec)
        self.assertIn("seed-launch-57", sec)
        self.assertNotIn("seed-launch-46", sec)
        for stale in ("还没做（B6.2）", "还没开始（B6.1）", "重做没有换上"):
            self.assertNotIn(stale, sec)
        for part in ("SIA 自己的 Line", "项目 Line", "Kernel Line", "（B6.3）", "（B6.4）", "内核代码不在这份仓库里"):
            self.assertIn(part, sec)

    # #803：内核递给选活的第 529 次 Run 的记录，和决定方对 B4.1、B4.2、B4.3、B4.6 回填的答复，都逐字
    RUN_529_RECORD = (
        "第 529 次 Run「#792 [Kernel] 派活进程先换 Kernel 再读配置（#710 拆小重提的第 1 件，只做这一件）。"
        "要达到的行为：派活进程发现运行的 Kernel 已经换了（…」：已完成——Kernel 改动已经批准并换上"
        "（coordinator 于 2026-12-13T09:44:42+08:00 批准）：seed-launch-62-a1a4b56f → kl-a-0529-65b52c69。"
        "换上之前的现有检查里有 2 项在检查环境里旧 Kernel 也过不了（要真实登录等），没有算，要在有登录的地方另跑"
        "（事件 kernel_checks_not_runnable_here 里有名单）。新开工的 Run 用新 Kernel，派活进程下一轮自己换过去；"
        "之后是试用期，出问题由看护程序换回上一份好的。手动回去：`sia switch-kernel --back`。")
    RUN_529_ANSWER = (
        "Decision-maker: facts for this condition as of 2026-12-13. Run 499 installed a Kernel change built by a Run "
        "and approved by fingerprint. Since then Kernel Run 523 (#755) passed review on its third round but hit the "
        "60-minute Run limit before closing; its change was carried in by hand (PR 791), so it does not count as a "
        "Run-landed Kernel change. The Kernel now runs far fewer tests before review (PR 795, live as seed-launch-61), "
        "so #792 is the next real attempt. Mark the condition from the record of #792's Run, not from this answer.")

    def test_backfill_run_529_now(self):
        """#803 新测试一：B4.1 写满足并附这次 Run 的证据；B4.2、B4.6 写查不了并写明缺什么。B4.3 and B4.7: see #901."""
        b41 = self.now("B4.1")
        self.assertTrue(b41.startswith("满足（"), b41)
        for part in ("第 529 次 Run", "#792", "seed-launch-62-a1a4b56f → kl-a-0529-65b52c69", "2026-12-13", "仓库里证实不了"):
            self.assertIn(part, b41)
        want = {
            "B4.2": ("检查清单", "超集", "2 项", "kernel_checks_not_runnable_here"),
            "B4.6": ("哪一档", "逐条核对", "实例和候选内核无法自己产生批准", "永不可自改清单里的文件不会被自动批准",
                     "coordinator 于 2026-12-13T09:44:42+08:00 批准", "kl-a-0529-65b52c69"),
        }
        for cid, parts in want.items():
            now = self.now(cid)
            self.assertRegex(now, r"^查不了：缺", cid)
            self.assertIn("2026-12-13", now, cid)
            self.assertIn("第 529 次 Run", now, cid)
            for part in parts:
                self.assertIn(part, now, cid)
        for cid in ("B4.1", "B4.2", "B4.3", "B4.6"):
            self.assertNotIn("在做，未换上", self.now(cid), cid)
            self.assertNotIn("2026-12-10", self.now(cid), cid)
        self.assertTrue(self.now("B4.7").startswith("不满足"))
        # bootstrap-check 跟着清单走：B4.1 记为满足
        from sia import bootstrap_check as bc
        text, _ = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT)
        self.assertEqual(text.splitlines()[-1], TOTAL_LINE)
        b41_line = next(ln for ln in text.splitlines() if ln.startswith("B4.1："))
        self.assertIn("清单记录的“现在”是：满足", b41_line)

    def test_backfill_run_529_paragraph(self):
        """#803 新测试二：新回填段的位置、两段原文逐字、要点；前两段回填原样留着。"""
        lines = TEXT.splitlines()
        para = next(ln for ln in lines if ln.startswith("**回填（2026-12-13，第 529 次 Run 的记录）**"))
        k46 = next(ln for ln in lines if ln.startswith("**回填（2026-12-12，内核 seed-launch-46）**"))
        k57 = next(ln for ln in lines if ln.startswith("**回填（2026-12-12，内核 seed-launch-57）**"))
        self.assertLess(TEXT.index(k46), TEXT.index(k57))
        self.assertLess(TEXT.index(k57), TEXT.index(para))
        self.assertLess(TEXT.index(para), TEXT.index("**bootstrap-check 的口径**"))
        for part in (self.RUN_529_RECORD, self.RUN_529_ANSWER, "Mark the condition from the record of",
                     "kernel_checks_not_runnable_here", "B4.1、B4.2、B4.3、B4.6 四条的“现在”", "“怎么查”和编号不动",
                     "B4.7 不动", "内核递给选活的材料", "Kernel 一侧的事实，仓库里证实不了", "开头那个词的取法",
                     "所以写“满足”", "仍写“查不了”", "不猜"):
            self.assertIn(part, para)
        # 前两段没有被改写：各自的开头和结尾都在，也没有混进这次的内容
        self.assertTrue(k46.endswith("B5.5、B6.4、B7.4、B8.4、B9.4 五条端到端条件这次没有回填。"))
        self.assertIn("B5.1 到 B5.4、B6.1 到 B6.3、B7.2、B7.3、B8.1 到 B8.3、B9.1 到 B9.3 共 15 条", k46)
        self.assertTrue(k57.endswith("B6.4 这次没有回填。"))
        self.assertIn("这次改的是 B6.1、B6.2、B6.3 三条的“现在”", k57)
        for old in (k46, k57):
            self.assertNotIn("529", old)
            self.assertNotIn("2026-12-13", old)
        # “把握”一段的括号里写明 B4.1 的依据
        grasp = TEXT.split("现在能证实“满足”的只有", 1)[1].split("）", 1)[0]
        self.assertRegex(grasp, r"B4\.1 的依据是[^；）]*第 529 次 Run 的记录[^；）]*仓库里证实不了")

    def test_backfill_run_529_goal_appendix(self):
        """#803 新测试三：goal.md 附录“SIA 自己改内核”一节记上这次 Run，“没有”那条只说还缺什么。"""
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        sec = goal.split("\n### SIA 自己改内核", 1)[1].split("\n### ", 1)[0]
        for part in ("已有（内核，2026-12-13，第 529 次 Run 的记录）", "#792", "由 Run 实现", "批准后换上", "kl-a-0529-65b52c69",
                     "仓库里证实不了", "0004", "0006", "0007", "0019", "内核代码不在这份仓库里", "更严的检查", "自动退回"):
            self.assertIn(part, sec)
        self.assertNotIn("都查不到", sec)
        missing = next(ln for ln in sec.splitlines() if ln.startswith("- 没有"))
        self.assertNotIn("由 Run 实现", missing)  # 不与新加的那条矛盾
        for part in ("更严的检查的清单与对照", "B4.7 要的那一套记录"):  # #908: was 自动退回的真实记录
            self.assertIn(part, missing)

    # #814：决定方 2026-12-13 核对批准 Order 的 Agent 的两段答复（出自 planning/carry-over.md），逐字
    KEEPER_ANSWER_1 = (
        "Facts checked by the decision-maker on 2026-12-13 from sia keeper report and the Kernel config "
        "(keeper mode on, orders act, 2 per round, 10 per day, allow empty; picking.auto_approve false). "
        "(1) The approving Agent has approved Orders itself in act mode: 2 in total (#783 in round k-0019, "
        "#788 in round k-0021); both were then built and switched on (versions 241, 243) with no approval or "
        "rewrite by a person in between. In act mode it has judged 9 Orders: approved 2, handed 7 to a person; "
        "today 6 judged, 1 approved, 5 handed over. (2) So B7.3 'only records, has not decided one' is out of "
        "date: it has decided and acted. It is not yet 'the owner is asked only for exceptions': most Orders "
        "are still handed to a person, because the content screen hands over wording such as deleting data or "
        "credentials, and all Kernel Line Orders are person-only by rule. (3) B2.8: triage is not in the "
        "hands-off mode; no triage setting is in the config. B2.8 stays not met. (4) B7.4, the approving "
        "Agent's prompt following the pstack way: not checked by me against the prompt text; leave it as not "
        "verified, do not mark it met. A documentation-only backfill Order with exactly these facts is welcome.")
    KEEPER_ANSWER_2 = (
        "B2.8 stays not met: triage is not in the hands-off mode (checked 2026-12-13: no triage setting in the "
        "Kernel config; labels are applied, decisions still go to a person). See the answer to item 348 for "
        "B7.3 and B7.4.")
    # 被取代的那段 2026-12-12 的答复（原来在 BACKFILL_1212["B7.3"] 里），留底在新回填段，逐字
    B73_SUPERSEDED_1212 = (
        "not satisfied. Checked by the decision-maker outside the repository on 2026-12-12. Kernel in use: "
        "seed-launch-46. The approving Agent (keeper) and the planning Run have pstack loaded like every Claude "
        "Code instance, but their prompts do not call any pstack skill or follow a pstack practice. The approving "
        "Agent currently only records verdicts (advise) and has decided nothing by itself because the Kernel's "
        "content screen sends almost every Order to a person; a more precise screen is being built and reviewed "
        "by the decision-maker.")
    # 改之前 B7.3 的“现在”全文：用来证明下面的检查认得出旧文字
    B73_OLD_NOW = (
        "不满足（2026-12-12 决定方回填，内核 seed-launch-46；批准 Order 的 Agent 和选活 Run 像每个 Claude Code 实例一样"
        "加载了 pstack，但它们的提示没有用 pstack 的任何技能或做法；批准 Order 的 Agent 现在只记录结论、还没有自己决定过一件，"
        "因为 Kernel 的内容筛查把几乎每张 Order 都送给人，更准的筛查正在做）。选活这一半已做（2026-12-12，工作项 #754："
        "写进选活的规矩 `docs/agents/picking-work.md` 第 13 条，草稿里每条关于仓库现状的说法都要带在运行版本里跑出来的命令和输出）；"
        "剩下批准 Order 的 Agent 那一半在 Kernel、由决定方直接做，两半都做成才算满足。决定方答复原文：" + B73_SUPERSEDED_1212)
    B73_PARTS = ("2026-12-13 决定方回填", "#783", "#788", "k-0019", "k-0021", "241", "243",
                 "选活这一半已做", "#754", "第 13 条", "没有核对")
    # 改之前四段回填各自全文的 sha256（一段一行）
    OLD_BACKFILL_SHA256 = {
        "**回填（2026-12-10，内核 seed-launch-12）**": "a783ed345e93cc8c1b3b307a0bf7439c0abd7a6b19337330000b8f7735f3be28",
        "**回填（2026-12-12，内核 seed-launch-46）**": "ec704de067f17ba3a2a8bc403efb244f477dd714740426100a2f51f4ede8d0e3",
        "**回填（2026-12-12，内核 seed-launch-57）**": "2ae8b254fb4e7258c57886499c30192c6fcdb1ec1675fb54bb2a6b8fccf9b254",
        "**回填（2026-12-13，第 529 次 Run 的记录）**": "fe76009258e4b72ca6b809bd6318d4f18523da0c8e6310afe9aa3bd0063f62cc",
    }
    KEEPER_HEAD = "**回填（2026-12-13，决定方核对批准 Order 的 Agent）**"

    # #883: the record excerpts the decision-maker gave on 2026-12-14, word for word (line breaks as spaces)
    RECORDS_SOURCE = (
        "they are from the Kernel records (kernel/records/events.jsonl and "
        "kernel/runs/keeper/k-0033/001-keeper.out), read by the decision-maker on 2026-12-14.")
    B73_RECORD = (
        'B7.3 (keeper, round k-0033, Kernel seed-launch-75-0f342572, 2026-12-14T01:36 +08:00). The keeper first '
        'tool call in 001-keeper.out is: {"type":"tool_use","name":"Read","input":{"file_path":'
        '"/Users/hhdz/SIA/sia-home/kernel/kernels/seed-launch-75-0f342572/kernel/vendor/pstack/skills/poteto-mode/'
        'worker.md"}}. The round then recorded: 2026-12-14T01:36:20+08:00 keeper_action round k-0033 index 0 mode '
        'on outcome executed action escalate. The keeper kickoff in that Kernel (kernel/keeper.py, merged in PR '
        '877) starts with the line "Read /Users/hhdz/SIA/sia-home/kernel/kernels/seed-launch-76-9d3cf9c4/kernel/'
        'vendor/pstack/skills/poteto-mode/worker.md before anything else." The picking half was recorded in #754.')
    B51_RECORD = (
        "B5.1, two Runs, both resumed by the Kernel with no person action between the pause and the resume: "
        "Run a-0481 (#709), Kernel seed-launch-47-6e75b916: 2026-12-12T01:28:52+08:00 kernel_pr_failed; "
        "2026-12-12T01:28:52+08:00 attempt_paused status stopped phase kernel_waiting; 2026-12-12T01:28:57+08:00 "
        "self_resumed cause github count 1; 2026-12-12T01:28:57+08:00 worker_started action resume; "
        "2026-12-12T01:28:57+08:00 attempt_resumed; 2026-12-12T01:28:57+08:00 attempt_paused status waiting (the "
        "candidate frozen, waiting for approval, which is where it should be). "
        "Run a-0497 (#715), Kernel seed-launch-51-4a0f220f: 2026-12-12T12:31:23+08:00 kernel_pr_failed; "
        "2026-12-12T12:31:23+08:00 attempt_paused status stopped phase kernel_waiting; 2026-12-12T12:31:28+08:00 "
        "self_resumed cause github count 1.")
    ORDER_883_HEAD = "**回填（2026-12-14，Order #883）**"

    def test_order_883_b73_met_with_the_record(self):
        """#883: B7.3 is met; its "now" ends with the record excerpt word for word and says what it does not show."""
        now = self.now("B7.3")
        self.assertTrue(now.startswith("满足（2026-12-14, Order #883"))
        self.assertTrue(now.endswith("Kernel record excerpt: " + self.B73_RECORD))
        before = now.split("Kernel record excerpt: ", 1)[0]
        for part in ("read from the Kernel records by the decision-maker", "could not read the records itself",
                     "Both halves", "k-0033", "seed-launch-75-0f342572", "first tool call", "#754", "rule 13",
                     "What this shows", "What it does not show", "B7.4", "seed-launch-76-9d3cf9c4"):
            self.assertIn(part, before, part)
        for stale in ("没有核对", "不满足", "do not call any pstack skill"):
            self.assertNotIn(stale, now, stale)
        from sia import bootstrap_check as bc
        text, _ = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT)
        self.assertEqual(text.splitlines()[-1], TOTAL_LINE)
        b73_line = next(ln for ln in text.splitlines() if ln.startswith("B7.3："))
        self.assertIn("清单记录的“现在”是：满足", b73_line)

    def test_order_883_b51_half_shown_stays_unmet(self):
        """#883: B5.1 records the two real resumes word for word, says which half is missing, and is not met."""
        now = self.now("B5.1")
        self.assertTrue(now.startswith("查不了：only half of it has a real record (2026-12-14, Order #883)"))
        self.assertIn("Kernel record excerpt: " + self.B51_RECORD, now)
        self.assertTrue(now.endswith("决定方答复原文：" + self.B51_ANSWER_1212))
        before = now.split("Kernel record excerpt: ", 1)[0]
        for part in ("a-0481", "a-0497", "failed GitHub step", "five seconds later without a person",
                     "Not shown: a restart of the whole factory", "the dispatcher never stopped", "stays unmet",
                     "What is missing", "could not read the records itself"):
            self.assertIn(part, before, part)
        self.assertNotIn("真实运行里还没发生过", now.split("决定方答复原文：", 1)[0])
        from sia import bootstrap_check as bc
        text, _ = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT)
        self.assertIn("B5.1：查不了——还没有自动检查\n", text)

    def test_order_883_paragraph(self):
        """#883: a sixth backfill paragraph: the count before and after, the source, and the open question."""
        paras = [ln for ln in TEXT.splitlines() if ln.startswith("**回填（")]
        para = paras[5]
        self.assertTrue(para.startswith(self.ORDER_883_HEAD))
        self.assertLess(TEXT.index(paras[4]), TEXT.index(para))
        self.assertLess(TEXT.index(para), TEXT.index("**bootstrap-check 的口径**"))
        for part in ("25 of 47", "26 of 47", "B7.3", "B5.1", self.RECORDS_SOURCE, "could not read",
                     "B4.2, B4.6 and B6.3 stay unmet", "Open question to the decision-maker",
                     "B1.3, B1.4, B1.5, B2.3, B2.6 and B5.2", "fingerprint", "superset",
                     "`sia status`", "B2.6", "Chinese and the English"):
            self.assertIn(part, para, part)
        for cid in ("B4.2", "B4.6", "B6.3"):
            self.assertTrue(self.now(cid).startswith("查不了"), cid)
        self.assertTrue(self.now("B4.7").startswith("不满足"))

    # #901: the three record excerpts in the Order, word for word, one tuple entry per line of the Order
    ORDER_901_HEAD = "**回填（2026-12-14，Order #901）**"
    ORDER_901_EXCERPTS = {
        "Excerpt 1 of Order #901, the rollback drill (B4.3, B5.4, B4.7):": (
            "**Rollback drill, 2026-12-14, isolated scratch home, guard from Kernel master 9d3cf9c, stand-in agent, "
            "run by the decision-maker's helper (for B4.3, B5.4, and the second half of B4.7).** guard.log, word for word:",
            '- 2026-12-14T02:23:41+08:00 master-9d3cf9c4 passed its trial period (1 succeeded Runs, 44 seconds); '
            'recorded as "the last good one"',
            "- 2026-12-14T02:23:45+08:00 Swapped in bad-dispatcher-bcbf0a78; its trial period starts. On a failure it "
            "goes back to master-9d3cf9c4",
            "- 2026-12-14T02:24:21+08:00 Kernel bad-dispatcher-bcbf0a78 failed in its trial period: the dispatcher has "
            "not come up 33 seconds after switching to it. The guard has pointed the current Kernel back at "
            "master-9d3cf9c4, and restarted dispatch from it",
            "- After the rollback a new Order was placed and its Run finished at 02:24:42 on master-9d3cf9c4.",
            "- Negative case: 2026-12-14T02:25:36+08:00 The first 3 Runs that Kernel bad-runs-de24bf58 started in its "
            "trial period all failed, none succeeded. The guard did not roll it back (alert only).",
            "What this does not show: a rollback on the live home. The live home's guard has never had to roll back. "
            "The drill changed two guard settings to shorten it (grace 30 seconds, pass after 1 Run)."),
        "Excerpt 2 of Order #901, a project on its own Line (B8.2, B6.4):": (
            "**A project on its own Line (for B8.2 and the project-Line third of B6.4).** On 2026-12-14 the Line `web` "
            "(copy 1, fingerprint a40f3d6d0329) was installed and set for project console (`sia project line console "
            "web`). Kernel events for Run a-0602, word for word:",
            "- 2026-12-14T02:34:26+08:00 attempt_started ref console#86",
            "- 2026-12-14T02:43:50+08:00 segment_ended status succeeded reason 编排方案“web”的节点都已做完。",
            "- 2026-12-14T02:44:11+08:00 project_pr_opened project console pr 87 branch sia/a-0602",
            "- 2026-12-14T02:44:17+08:00 attempt_ended status succeeded reason Done. Merged into branch main of the "
            "project repo William2333ZZ/sia-console (PR #87)",
            "Runs a-0606 (console#88, PR 90) and a-0607 (console#89, PR 91) followed on the same Line the same day. "
            "Kernel then: seed-launch-76 and later."),
        "Excerpt 3 of Order #901, a follow-up approved by triage (B2.8):": (
            "**Follow-up approved by triage and built with no person (for B2.8).** Triage decision 84 (2026-12-14) "
            "approved the follow-up from Run a-0600 by itself; Run a-0603 (#887) built it and version 262 was "
            "installed. No `sia accept` or `sia approve` by a person on #887.",),
    }
    ORDER_901_POINTER = "The whole excerpt is under the 2026-12-14 Order #901 paragraph near the top of this file"

    def quoted_under(self, label):
        """The lines of the block quote that follows the label line, quote marks and empty quote lines dropped."""
        lines = TEXT.splitlines()
        rest = lines[lines.index(label) + 1:]
        self.assertEqual(rest[0], "", label)
        out = []
        for line in rest[1:]:
            if not line.startswith(">"):
                break
            if line.rstrip() != ">":
                self.assertTrue(line.startswith("> "), line)
                out.append(line[2:])
        return tuple(out)

    def test_order_901_excerpts_word_for_word(self):
        """#901: each of the Order's three excerpts is in the checklist once, word for word, under the new paragraph."""
        paras = [ln for ln in TEXT.splitlines() if ln.startswith("**回填（")]
        self.assertTrue(paras[6].startswith(self.ORDER_901_HEAD))
        self.assertLess(TEXT.index(paras[5]), TEXT.index(paras[6]))
        at = TEXT.index(paras[6])
        for label, excerpt in self.ORDER_901_EXCERPTS.items():
            self.assertEqual(TEXT.count(label), 1, label)
            self.assertLess(at, TEXT.index(label), label)
            at = TEXT.index(label)
            self.assertEqual(self.quoted_under(label), excerpt, label)
        self.assertLess(at, TEXT.index("**bootstrap-check 的口径**"))

    def test_order_901_paragraph(self):
        """#901: the count before and after, each changed condition with its excerpt, the part-shown ones, the source."""
        para = next(ln for ln in TEXT.splitlines() if ln.startswith(self.ORDER_901_HEAD))
        for part in ("26 of 47", "29 of 47", "Three conditions changed state, each from cannot check to met",
                     "B4.3 and B5.4, both carried by the rollback drill excerpt",
                     "B8.2, carried by the project Line excerpt", "stay unmet", "B4.7 (", "B6.4 (", "B2.8 (",
                     '"in the Kernel\'s records and in the decision-maker\'s own folder"', "the builder cannot read",
                     "word for word", "this repository cannot confirm", "not on the live home", "alert only",
                     "B5.5", "B8.4"):
            self.assertIn(part, para, part)

    def test_order_901_met(self):
        """#901: B4.3, B5.4 and B8.2 are met; each quotes the record line that carries it and says what is not shown."""
        rollback = ("2026-12-14T02:24:21+08:00 Kernel bad-dispatcher-bcbf0a78 failed in its trial period: the dispatcher "
                    "has not come up 33 seconds after switching to it. The guard has pointed the current Kernel back at "
                    "master-9d3cf9c4, and restarted dispatch from it")
        want = {
            "B4.3": (rollback, "an isolated environment", "from before the switch", "live home", "stand-in",
                     "bad-runs-de24bf58", "alert only"),
            "B5.4": (rollback, "After the rollback a new Order was placed and its Run finished at 02:24:42 on "
                     "master-9d3cf9c4", "an isolated environment", "live home", "stand-in", "bad-runs-de24bf58",
                     "alert only"),
            "B8.2": ("2026-12-14T02:43:50+08:00 segment_ended status succeeded reason 编排方案“web”的节点都已做完。",
                     "`sia project line console web`", "a-0602", "console#86", "a-0606", "a-0607", "B8.4"),
        }
        for cid, parts in want.items():
            now = self.now(cid)
            self.assertTrue(now.startswith("满足（2026-12-14, Order #901）。Every part of the how-to-check is in the "), cid)
            for part in parts + ("What it does not show", self.ORDER_901_POINTER, "could not read"):
                self.assertIn(part, now, (cid, part))
        # the 2026-12-12 answers these two lines used to lead with stay at the end, word for word
        for cid, answer in (("B5.4", self.B54_ANSWER_1212), ("B8.2", self.B82_ANSWER_1212)):
            self.assertTrue(self.now(cid).endswith("决定方答复原文：" + answer), cid)
            self.assertIn("The 2026-12-12 backfill follows", self.now(cid), cid)
        from sia import bootstrap_check as bc
        text, _ = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT)
        self.assertEqual(text.splitlines()[-1], TOTAL_LINE)
        for cid in want:
            line = next(ln for ln in text.splitlines() if ln.startswith(cid + "："))
            self.assertIn("清单记录的“现在”是：满足", line, cid)

    def test_order_901_part_shown_stays_unmet(self):
        """#901: B6.4 and B2.8 have new evidence, name the part that is missing, and are not met.
        B4.7 was reworded by #923 to agree with the decision-maker's words (test_order_923_b47_first_half)."""
        want = {
            "B6.4": ("查不了：one Line of the three has a record", "a-0602",
                     "SIA's own Line and one on the Kernel Line", "the one owner", "the same place", "repair"),
            "B2.8": ("不满足：only part of it has a record", "a-0600", "decision 84", "a-0603", "#887", "version 262",
                     "rule number", "rewrote", "2026-12-10", "放手"),
        }
        from sia import bootstrap_check as bc
        text, _ = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT)
        for cid, parts in want.items():
            now = self.now(cid)
            self.assertTrue(now.startswith(parts[0]), cid)
            for part in parts + ("(2026-12-14, Order #901). Shown: ","Not shown", "What is missing", self.ORDER_901_POINTER, "could not read"):
                self.assertIn(part, now, (cid, part))
            line = next(ln for ln in text.splitlines() if ln.startswith(cid + "："))
            self.assertNotIn("清单记录的“现在”是：满足", line, cid)

    # #908: the decision-maker's decision of 2026-12-14 on when the guard goes back (planning/carry-over.md), word for word
    GUARD_DECISION = (
        "The guard goes back by itself only when the new version does not start or stops answering; when its work "
        "fails, an alert is right, because work can fail for reasons that are not the version's fault and an instance "
        "must not be able to throw out a Kernel by failing on purpose (this is the guard's stated design)")

    def test_order_908_guard_goes_back_wording(self):
        """#908: B5.4 and B4.3 say when the guard goes back by itself, and carry the decision word for word."""
        lines = {c[0]: c[3] for c in conditions()}
        for cid in ("B4.3", "B5.4"):
            self.assertIn("does not start or stops answering", lines[cid], cid)
            self.assertIn(self.GUARD_DECISION, self.now(cid), cid)
            self.assertIn("decision of 2026-12-14, word for word: " + self.GUARD_DECISION, self.now(cid), cid)
            self.assertIn("lert only is the intended behaviour", self.now(cid), cid)
            self.assertTrue(self.now(cid).startswith("满足"), cid)
        self.assertNotIn("So read the title as", lines["B4.3"])
        self.assertNotIn("recorded here as not rolled back", lines["B5.4"])
        head = "- **B5.4 看护程序自己退回（the guard rolls back by itself）。** "
        self.assertTrue(lines["B5.4"].startswith(head))
        after = lines["B5.4"][len(head):].split("怎么查：", 1)[0]
        self.assertNotIn("跑不下去", after)
        for part in ("does not start or stops answering", "with no person", "the guard alerts and a person decides"):
            self.assertIn(part, after, part)
        title = lines["B4.3"].split("**")[1]
        self.assertNotEqual(title, "B4.3 换上后出问题会自动退回。")
        self.assertNotIn("出问题会自动退回", title)
        self.assertIn("does not start or stops answering", title)
        b47 = self.now("B4.7")
        self.assertTrue(b47.startswith("不满足"))
        self.assertIn("Its second half needs a Kernel that SIA installed itself being rolled back by the guard on this "
                      "home; the 2026-12-14 drill was in an isolated home with hand-made Kernels, so it does not show "
                      "that.", b47)

    def test_order_908_goal_appendix(self):
        """#908: the appendix of docs/goal.md agrees with the checklist on B5.4, B8.2, B4.3, B4.2 and B4.7."""
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        appendix = goal.split("\n## 附录：离闭环还差什么", 1)[1]
        for old in ("自动退回有 Kernel 测试，还没有真实退回过（B5.4）", "还没有一个真实的 Run 走过项目自己写明的非默认 Line",
                    "自动退回的真实记录（B4.3）"):
            self.assertNotIn(old, appendix, old)
        one = appendix.split("\n### 1. ", 1)[1].split("\n### ", 1)[0]
        b54 = next(ln for ln in one.splitlines() if "（B5.4）" in ln)
        clause = b54.rsplit("（B5.4）", 1)[0].rsplit("试用期；", 1)[1]
        for part in ("2026-12-14", "隔离环境", "演练", "派活进程没有起来", "看护程序自己退回", "正式的 home 上还没有需要退回过",
                     "Run 失败时它只告警", "设计如此"):
            self.assertIn(part, clause, part)
        five = appendix.split("\n### 5. ", 1)[1].split("\n### ", 1)[0]
        b82 = next(ln for ln in five.splitlines() if ln.endswith("harmony 还用默认 Line。"))
        self.assertTrue(b82.startswith("- 已有"))
        for part in ("a-0602", "Line `web`", "`sia project line console web`", "（B8.2）"):
            self.assertIn(part, b82, part)
        self.assertIn("`sia project onboard` 还没有在真实的新项目上用过", five)
        core = appendix.split("\n### SIA 自己改内核", 1)[1].split("\n### ", 1)[0]
        missing = [ln for ln in core.splitlines() if ln.startswith("- 没有")]
        self.assertEqual(len(missing), 1)
        for part in ("B4.2", "B4.7", "更严的检查", "SIA 自己换上的 Kernel 在这个 home 上被看护程序退回"):
            self.assertIn(part, missing[0], part)
        self.assertNotIn("B4.3", missing[0])
        have = [ln for ln in core.splitlines() if ln.startswith("- 已有") and "（B4.3）" in ln]
        self.assertEqual(len(have), 1)
        for part in ("2026-12-14", "隔离环境", "自动退回", "bad-dispatcher-bcbf0a78", "master-9d3cf9c4"):
            self.assertIn(part, have[0], part)

    def test_order_908_count_unchanged(self):
        """#908: wording only; the last line of the sia bootstrap-check report is the same as before."""
        from sia import bootstrap_check as bc
        text, _ = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT)
        self.assertEqual(text.splitlines()[-1], "47 个条件里满足 29 个（其中自动查出 9 个，清单记录 20 个）")

    # #923: B4.7 says one thing about its first half, the decision-maker's words of 2026-12-14 (Order #908): it is
    # shown many times. The #901 text said it was not shown; those words stay in the line only as the text it replaces.
    B47_FIRST_HALF = "Its first half is shown many times (for example Run a-0597 installed kl-a-0597-3212a3bc)"
    B47_901_WORDS = ("only its second half has a record",
                     "Not shown: the first half, one real Kernel change going the whole way as one record")

    def test_order_923_b47_first_half(self):
        """#923: B4.7 says one thing about its first half, the decision-maker's; the #901 words stay as the replaced text."""
        now = self.now("B4.7")
        self.assertTrue(now.startswith("不满足：its first half is shown many times"), now[:60])
        self.assertIn("reworded by Order #923 to agree with the decision-maker's words of 2026-12-14, Order #908", now)
        self.assertIn("word for word: B4.7 stays unmet. " + self.B47_FIRST_HALF + ".", now)
        for part in ("bad-dispatcher-bcbf0a78", "B4.6", "Not shown", "What is missing", self.ORDER_901_POINTER,
                     "could not read", "2026-12-10"):
            self.assertIn(part, now, part)
        live, _, replaced = now.partition("The #901 text this replaces said")
        self.assertTrue(replaced, "the replaced #901 words are kept")
        for words in self.B47_901_WORDS:
            self.assertNotIn(words, live, words)
            self.assertIn(words, replaced, words)
        from sia import bootstrap_check as bc
        text, _ = bc.run(ROOT / "docs" / "bootstrap-acceptance.md", ROOT)
        self.assertEqual(text.splitlines()[-1], TOTAL_LINE)
        line = next(ln for ln in text.splitlines() if ln.startswith("B4.7："))
        self.assertNotIn("清单记录的“现在”是：满足", line)

    def test_backfill_keeper_paragraph(self):
        """#814 新测试二：回填段由 4 段变 5 段；新段的位置、三段原文逐字、要点；前四段逐字没动。"""
        import hashlib
        paras = [ln for ln in TEXT.splitlines() if ln.startswith("**回填（")]
        self.assertEqual(len(paras), 7)
        self.assertEqual([p.split("**", 2)[1] for p in paras[:4]], [h.strip("*") for h in self.OLD_BACKFILL_SHA256])
        for para, (head, digest) in zip(paras, self.OLD_BACKFILL_SHA256.items()):
            self.assertTrue(para.startswith(head), head)
            self.assertEqual(hashlib.sha256(para.encode("utf-8")).hexdigest(), digest, head)
        para = paras[4]
        self.assertTrue(para.startswith(self.KEEPER_HEAD))
        self.assertLess(TEXT.index(paras[3]), TEXT.index(para))
        self.assertLess(TEXT.index(para), TEXT.index("**bootstrap-check 的口径**"))
        for part in (self.KEEPER_ANSWER_1, self.KEEPER_ANSWER_2, self.B73_SUPERSEDED_1212, "has decided nothing by itself",
                     "只改 B7.3 的“现在”", "“怎么查”和编号不动", "B2.8、B7.4 的“现在”一个字不动", "前面四段回填原样留着",
                     "`planning/carry-over.md`", "Kernel 一侧的事实，仓库里证实不了", "选活和动手方都没有自己核对",
                     "被这次取代", "留底", "开头那个词的取法", "仍写“不满足”", "stays not met", "leave it as not verified",
                     "不猜"):
            self.assertIn(part, para)
        # 被取代的那段英文只留在这一段里
        self.assertEqual(TEXT.count("has decided nothing by itself"), 1)

    def test_backfill_keeper_untouched_conditions(self):
        """#814 新测试三：B7.4 的“现在”一个字没动。B2.8 was rewritten by #901 and stays unmet."""
        self.assertTrue(self.now("B2.8").startswith("不满足"))
        self.assertEqual(self.now("B7.4"), "查不了：缺内核的运行记录（由决定方在仓库外核对后回填）。")

    def test_backfill_keeper_goal_appendix(self):
        """#814 新测试四：goal.md 附录第 4 节那一行改成新说法，第 2 节记上批准 Order 的 Agent 的现状。"""
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        self.assertNotIn("只记录结论，还没有自己决定过一件", goal)
        four = goal.split("\n### 4. ", 1)[1].split("\n### ", 1)[0]
        lines = [ln for ln in goal.splitlines() if "（B7.3）" in ln]
        self.assertEqual(len(lines), 1)
        self.assertIn(lines[0], four)
        for part in ("B7.3 is met", "2026-12-14", "Order #883", "k-0033", "#754", "2026-12-13", "2 Orders",
                     "most Orders are still handed to a person"):
            self.assertIn(part, lines[0], part)
        self.assertNotIn("仍是不满足", lines[0])
        two = goal.split("\n### 2. ", 1)[1].split("\n### ", 1)[0].splitlines()
        have = [ln for ln in two if ln.startswith("- 已有（内核，2026-12-13 决定方回填）")]
        self.assertEqual(len(have), 1)
        for part in ("自己动手档", "每轮最多 2 张", "每天最多 10 张", "2 张", "7 张", "9 张", "picking.auto_approve"):
            self.assertIn(part, have[0], part)
        old = "- 没有：分诊还没有开到放手档，真实运行里分诊 Agent 还没有上交过一件。"
        self.assertIn(old, two)  # 这一行原样留着
        self.assertIn("还不是只有例外才问主人，多数 Order 仍交给人。", two[two.index(old) + 1])

    def test_commands_line_matches_what_exists(self):
        """#883: the line no longer says `sia status` is missing, and it names exactly the registered commands."""
        from sia import commands
        line = next(ln for ln in TEXT.splitlines() if ln.startswith("**命令**"))
        self.assertNotIn("`sia status` 目前不存在", TEXT)
        self.assertIn("`sia status` exists", line)
        named = re.findall(r"`([a-z-]+)`", line.split("`sia/commands.py` registers", 1)[1])
        self.assertEqual(sorted(named), sorted(commands.COMMANDS))
        guide = (ROOT / "docs" / "operator-guide.md").read_text(encoding="utf-8")
        self.assertIn("| `status` | Runs, the queue, paused programs, projects and plan usage, in plain words |", guide)

    def test_b2_6_no_longer_says_advise_mode_is_current(self):
        """#883: the mode is the Order's sentence, word for word, marked as not checked by the builder."""
        now = self.now("B2.6")
        self.assertNotIn("两类都开在只给建议档", now)
        self.assertIn('"triage is on for labels, questions and projects since 2026-12-13"', now)
        self.assertIn("did not check it", now)

    def test_real_run_only_section_at_top(self):
        head, _, _ = TEXT.partition("## B1 ")
        self.assertLess(TEXT.index("## 只能靠真实运行满足的条件"), TEXT.index("[目标](goal.md)"))
        section = TEXT.split("## 只能靠真实运行满足的条件", 1)[1].split("\n**", 1)[0]
        for k in ("B1.6", "B2.4", "B2.8", "B3.7", "B4.7", "C1", "选活 Run 不为“让它们变满足”提单", "serves` 写成 B2.8"):
            self.assertIn(k, section)
        self.assertIn("第 8 条", section)
        self.assertNotIn("第 3、8 条", section)
        self.assertNotIn("B3.4", section)

    def test_grasp_sentence_lists_exactly_the_satisfied(self):
        """“把握”里列的已满足条件，与各条件“现在”写满足的完全一致。"""
        satisfied = {c[0] for c in conditions() if self.now(c[0]).startswith("满足")}
        sentence = TEXT.split("现在能证实“满足”的只有", 1)[1].split("（", 1)[0]
        listed = set()
        for part in sentence.replace("、", ",").split(","):
            m = re.fullmatch(r"\s*(B\d\.\d+)(?: 到 (B\d\.\d+))?\s*", part)
            self.assertIsNotNone(m, part)
            lo, hi = m.group(1), m.group(2) or m.group(1)
            for n in range(int(lo.split(".")[1]), int(hi.split(".")[1]) + 1):
                listed.add(f"{lo.split('.')[0]}.{n}")
        self.assertEqual(listed, satisfied)

    def test_b22_voided_and_rewritten(self):
        void = {c[0] for c in conditions()} - {c[0] for c in live(conditions())}
        self.assertIn("B2.2", void)
        self.assertIn("B2.5", void)  # 旧的端到端：后面加了新条件，按编号规矩先作废
        cur = {c[0]: c[3] for c in live(conditions())}
        new = [line for cid, line in cur.items() if "分诊 Agent" in line.split("**")[1]]
        self.assertEqual(len(new), 1)
        for k in ("triage-role.md", "关", "只给建议", "放手", "是否一致"):
            self.assertIn(k, new[0])
        self.assertTrue(self.now(re.match(r"- \*\*(B\d\.\d+)", new[0]).group(1)).startswith("满足"))  # 2026-12-10 内核已换上
        bench = [line for line in cur.values() if "基准一致率" in line.split("**")[1]]
        self.assertEqual(len(bench), 1)
        for k in ("sia/tests/triage_bench/", "docs/research/triage-bench-"):
            self.assertIn(k, bench[0])
        bid = re.match(r"- \*\*(B\d\.\d+)", bench[0]).group(1)
        # 现在的写法要和仓库现状一致：那两处存在才能写“满足”
        exists = (ROOT / "sia" / "tests" / "triage_bench").exists() and bool(
            list((ROOT / "docs" / "research").glob("triage-bench-*.md")))
        self.assertEqual(self.now(bid).startswith("满足"), exists)
        self.assertIn("端到端", live([c for c in conditions() if c[1] == 2])[-1][3])

    def test_repo_satisfiable_conditions_and_section(self):
        """#399：两条“仓库内可满足”的条件；专节列出它们。B2.9 已满足（#408），B1.7 已满足（#415）。"""
        got = {c[0]: c[3] for c in repo_satisfiable(conditions())}
        self.assertEqual(sorted(got), ["B1.7", "B2.10", "B2.9"])
        self.assertTrue(self.now("B1.7").startswith("满足"))
        self.assertTrue(self.now("B2.9").startswith("满足"))
        self.assertTrue(self.now("B2.10").startswith("满足"))
        self.assertIn("questions-runstate.json", got["B2.9"])
        self.assertIn("独立答对", got["B2.9"])
        self.assertIn("清单记录 b 个", got["B1.7"])
        section = TEXT.split("## 仓库内可满足、选活可以为它提单的条件", 1)[1].split("\n## ", 1)[0]
        for k in ("B1.7", "B2.9", "以后决定方新增这类条件"):
            self.assertIn(k, section)
        self.assertLess(TEXT.index("## 只能靠真实运行满足的条件"), TEXT.index("## 仓库内可满足、选活"))
        # 它们不在“只能靠真实运行”的清单里
        real = TEXT.split("## 只能靠真实运行满足的条件", 1)[1].split("\n## ", 1)[0]
        self.assertNotIn("B1.7", real)
        self.assertNotIn("B2.9", real)

    def test_b2_9_baseline_matches_bench_report(self):
        """#403：B2.9 写的上一轮基线数以基准报告的结论为准（独立答对 0 条）。"""
        b29 = {c[0]: c[3] for c in repo_satisfiable(conditions())}["B2.9"]
        self.assertIn("独立答对 0 条", b29)
        self.assertNotIn("独立答对 1 条", b29)
        report = (ROOT / "docs" / "research" / "triage-bench-questions.md").read_text(encoding="utf-8")
        self.assertIn("独立答对的是 0 条", report)

    def test_overall_section(self):
        self.assertIn("## 整体闭合", TEXT)

    def test_first_closed_loop_backfilled_408(self):
        """#408：第一条由选活提出并做成的链（#402）回填：B3.4、B3.7、B2.9、C1。"""
        for cid in ("B3.4", "B3.7", "B2.9"):
            self.assertIn("2026-12-10", self.now(cid), cid)
        self.assertIn("第 172 次 Run", self.now("B3.4"))
        self.assertIn("#402", self.now("B3.4"))
        self.assertIn("serves: B2.9", self.now("B3.4"))
        for k in ("#402", "第 174 次 Run", "第 133 版", "B2.9"):
            self.assertIn(k, self.now("B3.7"))
        self.assertIn("4 条（28.6%）", self.now("B2.9"))
        c1 = TEXT.split("**现在（C1）", 1)[1].split("**最小判据", 1)[0]
        for k in ("不满足", "#415", "#420", "手动", "2026-12-10", "第 172 次 Run", "#402", "第 174 次 Run", "第 133 版", "决定方（人的代理）", "只给建议", "没有开自动批准"):
            self.assertIn(k, c1)
        self.assertTrue(c1.startswith("：不满足"))
        # 条件文字不动：B3.4、B3.7 的标题与“怎么查”仍在
        self.assertIn("每次最多 3 张", TEXT)
        self.assertIn("认定：这张单的记录里有“选活 Run 提出”", TEXT)
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        self.assertIn("2026-12-10）：第一条由选活提出并做成的链（#402）", goal)

    def test_single_chain_not_called_closed_loop(self):
        """#529：C1 段和 goal.md 不再用“闭环”指单条链，改称“第一条由选活提出并做成的链（#402）”。"""
        c1 = TEXT.split("**现在（C1）", 1)[1].split("**最小判据", 1)[0]
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        for name, text in (("C1 段", c1), ("goal.md", goal)):
            for bad in ("第一次闭环", "这次闭环"):
                self.assertNotIn(bad, text, name)
            self.assertIn("第一条由选活提出并做成的链（#402）", text, name)

    def test_goal_appendix_case_count(self):
        goal = (ROOT / "docs" / "goal.md").read_text(encoding="utf-8")
        self.assertNotIn("只有这一次真实案例", goal)
        for k in ("#402", "#415", "#420", "第 164 次 Run 没交草稿"):
            self.assertIn(k, goal)

    def test_b2_10_how_to_check_matches_check(self):
        """B2.10“怎么查”与检查一致：按 B2.9 标准查新数据内容，读不到上一轮条数报不满足。"""
        line = next(c[3] for c in conditions() if c[0] == "B2.10")
        how = line.split("怎么查：", 1)[1].split("现在：", 1)[0]
        for k in ("非空的案例列表", "source_run_status", "blocked_by", "status",
                  "读不到就报不满足（不再按 4 算）"):
            self.assertIn(k, how)


if __name__ == "__main__":
    unittest.main()
