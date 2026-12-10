"""桌子（ADR-0027）：kernel/ 里要用工作项的 GitHub 通道和批准记录，一律从 kernel/desks.py 拿。

workflow_host 里的 channel、Items、next_item、_approve_and_lock、source_waiting 是 SIA 那张桌子的旧入口，
只为现有测试留着；内核自己再用，就可能把一个仓库的编号用到另一个仓库上。
"""

import ast
import unittest
from pathlib import Path

from kernel import boundaries

REPO = Path(__file__).resolve().parent.parent
KERNEL = REPO / "kernel"
OLD = {"channel", "Items", "next_item", "_approve_and_lock", "source_waiting"}
HOST = "workflow_host"
DESKS = KERNEL / "desks.py"


def bare_uses(source: str, in_host: bool) -> list[int]:
    """用了旧入口的行号。in_host：这是 workflow_host.py 自己，裸名字也算。"""
    tree = ast.parse(source)
    hosts = {HOST}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            hosts |= {n.asname for n in node.names if n.asname and n.name.split(".")[-1] == HOST}
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == HOST:
                found += [node.lineno for n in node.names if n.name in OLD or n.name == "*"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in OLD:
            v = node.value
            if (isinstance(v, ast.Name) and v.id in hosts) or (isinstance(v, ast.Attribute) and v.attr == HOST):
                found.append(node.lineno)
        elif in_host and isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in OLD:
            found.append(node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr == "from_config" and isinstance(node.value, ast.Name) \
                and node.value.id == "github_channel" and not in_host:
            found.append(node.lineno)
        elif isinstance(node, ast.Constant) and (
                node.value == "github-todo.json" or (node.value == "items.json" and not in_host)):
            found.append(node.lineno)
    return sorted(set(found))


class OnlyThroughADesk(unittest.TestCase):
    def test_kernel_code_takes_channels_and_items_from_a_desk(self):
        found = [f"{p.relative_to(REPO)}:{n}" for p in boundaries.sources(KERNEL, skip=(KERNEL / "vendor",))
                 if p != DESKS for n in bare_uses(p.read_text(), p.name == f"{HOST}.py")]
        self.assertEqual(found, [], "\n这些地方绕过了桌子。某次 Run 的单用 desks.of_run(k, a)，SIA 自己的用 "
                                    "desks.sia(k)，再取 .gh、.items（ADR-0027）。")

    def test_the_check_notices_every_way_around_a_desk(self):
        for bad in ("workflow_host.channel(k)", "f = workflow_host.Items", "kernel.workflow_host.next_item(k, g)",
                    "from kernel.workflow_host import Items", "from kernel import workflow_host as w\nw.channel(k)",
                    "github_channel.from_config(raw, d)", "p = d / 'items.json'", "p = d / 'github-todo.json'"):
            self.assertTrue(bare_uses(bad, False), bad)
        self.assertTrue(bare_uses("gh = channel(k)", True))
        self.assertEqual(bare_uses("projects.channel(k, p)\nchannel(k, p)\ndesks.sia(k).items.get(1)", False), [])


if __name__ == "__main__":
    unittest.main()
