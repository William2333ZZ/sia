"""选活建单时打上草稿的标签；选活材料写出后续单的标签和 Kernel 候选被拒的原因（#709）。

不起实例、不联网：直接调用内核里的函数，用假 GitHub 和一次性目录。
"""
import json
import tempfile
import types
import unittest
from pathlib import Path

from kernel import kernel_flow, order_drafts, picking
from kernel.github_channel import FakeGitHub


def draft(**over) -> dict:
    d = {"raw_request": "你先自举起来", "qa": [], "deliverable": "[Kernel] 建单时打上草稿的标签",
         "out_of_scope": [], "acceptance": ["有测试"], "line": {"name": "default", "reason": "x"},
         "depends_on": [], "references": [], "status": "draft"}
    d.update(over)
    return d


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="sia-picking-labels-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.gh = FakeGitHub(self.root / "fake-github.json")


class LabelsOnTheItem(Case):
    def file(self, **over) -> list:
        order = draft(**over)
        n = picking._file_item(self.gh, order, order_drafts.title(order), order_drafts.body(order, "a-0001"))
        return self.gh.get_issue(n)["labels"]

    def test_the_allowed_list_is_the_kernel_line_label(self):
        self.assertIn(kernel_flow.LABEL, order_drafts.ALLOWED_LABELS)
        self.assertEqual(kernel_flow.LABEL, "kernel-line")

    def test_a_draft_labelled_kernel_line_becomes_an_item_with_that_label(self):
        self.assertEqual(self.file(labels=["kernel-line"]), [picking.LABEL, "kernel-line"])

    def test_labels_off_the_list_are_not_put_on(self):
        self.assertEqual(self.file(labels=["ready-for-agent", "sia-failed", "project:front", "p0"]), [picking.LABEL])
        self.assertEqual(self.file(labels=["bug", "kernel-line", "kernel-line", " kernel-line "]),
                         [picking.LABEL, "kernel-line"])

    def test_no_labels_or_malformed_labels_leave_the_item_as_before(self):
        for bad in (None, "kernel-line", {"kernel-line": True}, [["kernel-line"]], [7, None], []):
            with self.subTest(labels=bad):
                self.assertEqual(self.file(labels=bad), [picking.LABEL])
        order = draft()
        self.assertNotIn("labels", order)
        self.assertEqual(order_drafts.labels(order), [])


def run(number: int, status: str, **over) -> dict:
    a = {"id": f"a-{number:04d}", "number": number, "request": f"第 {number} 件事", "status": status,
         "phase": "done", "item": {"number": 100 + number, "labels": []}, "calls": []}
    a.update(over)
    return a


class Materials(Case):
    def write(self, issues: list, attempts: list) -> Path:
        k = types.SimpleNamespace(kernel_dir=self.root / "kernel")
        a = {"id": "a-0099", "number": 99, "kind": picking.KIND, "workspace": str(self.root / "ws")}
        picking._write_materials(k, a, issues, attempts, {}, None, "")
        return self.root / "ws" / "review" / picking.PLANNING_DIR

    def event(self, kind: str, attempt: str, **details) -> None:
        f = self.root / "kernel" / "records" / "events.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"time": "t", "event": kind, "attempt": attempt, **details}, ensure_ascii=False)
        with open(f, "a", encoding="utf-8") as out:
            out.write(line + "\n")

    def test_followups_show_the_labels_each_held_item_carries(self):
        kernel = self.gh.create_issue("[Kernel] 改内核的一件事", "正文甲", labels=("needs-triage", "kernel-line"))
        bare = self.gh.create_issue("普通的一件事", "正文乙", labels=("needs-triage",))
        text = (self.write(self.gh.list_issues(), []) / "followups.md").read_text()
        first, second = text.split(f"## #{bare} ")
        self.assertIn(f"## #{kernel} [Kernel] 改内核的一件事", first)
        self.assertIn("标签：needs-triage、kernel-line", first)
        self.assertIn("标签：needs-triage\n", second)
        self.assertNotIn("kernel-line", second)
        self.assertIn("正文甲", first)
        self.assertIn("正文乙", second)

    def test_recent_runs_show_why_a_kernel_candidate_was_rejected(self):
        why = "静态把关没过：kernel/x.py 第 3 行有名单外的字符"
        self.event("kernel_candidate_rejected", "a-0002", reason="更早的一条", kernel="k-1")
        self.event("kernel_candidate_rejected", "a-0002", reason=why, kernel="k-1")
        self.event("kernel_candidate_submitted", "a-0003", reason="不是被拒，不该出现")
        attempts = [run(1, "succeeded"), run(2, "failed", kind=kernel_flow.KIND, reason="所以没有换 Kernel。"),
                    run(3, "failed", reason="别的原因")]
        text = (self.write([], attempts) / "recent-runs.md").read_text()
        lines = text.splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith("- 第 2 次 Run"))
        self.assertEqual(lines[at + 1], f"  Kernel 候选被拒的原因：{why}")
        self.assertEqual(text.count("Kernel 候选被拒的原因"), 1)
        self.assertNotIn("不是被拒", text)
        self.assertNotIn("更早的一条", text)

    def test_recent_runs_are_as_before_without_a_rejection_and_survive_broken_event_lines(self):
        f = self.root / "kernel" / "records" / "events.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text('{"event": "kernel_candidate_rejected", 坏的一行\n[1, "kernel_candidate_rejected"]\n'
                     '{"event": "kernel_candidate_rejected", "attempt": "a-0001", "reason": 5}\n')
        text = (self.write([], [run(1, "failed", reason="没做成")]) / "recent-runs.md").read_text()
        self.assertIn("- 第 1 次 Run", text)
        self.assertIn("：失败——没做成\n", text)
        self.assertNotIn("Kernel 候选被拒的原因", text)

    def test_a_long_reason_is_cut(self):
        self.event("kernel_candidate_rejected", "a-0001", reason="长" * 2000)
        text = (self.write([], [run(1, "failed")]) / "recent-runs.md").read_text()
        self.assertIn("长" * picking.KERNEL_REJECTION_CHARS + "…", text)
        self.assertNotIn("长" * (picking.KERNEL_REJECTION_CHARS + 1), text)


if __name__ == "__main__":
    unittest.main()
