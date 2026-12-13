"""Desks (ADR-0027): code in kernel/ that needs an Order's GitHub channel or approval records always takes them from kernel/desks.py.

workflow_host's channel, desks' Items and order_ops' _approve_and_lock are old entries to SIA's desk, kept only for
existing tests; if the Kernel used them again, it could apply one repository's numbers to another. order_queue's
next_item and source_waiting are deleted; their names stay in OLD: they must not come back.
"""

import ast
import re
import unittest
from pathlib import Path

from kernel import boundaries, desks

REPO = Path(__file__).resolve().parent.parent
KERNEL = REPO / "kernel"
# The ways to build a channel: needed only by the channel's own file, a project repository's channel
# (kernel/project_tree.py), and the fake channel in a throwaway home.
MAKERS = {"GhGitHub", "FakeGitHub", "Retrying", "from_config"}
MAY_MAKE = {"kernel/github_channel.py", "kernel/project_tree.py", "kernel/roundtrip_check.py"}
FILES = re.compile(r"(^|/)(items|github-todo)\.json$")
OLD = {"channel", "Items", "next_item", "_approve_and_lock", "source_waiting"}
HOST = "workflow_host"
HOSTS = {HOST, "desks", "order_ops", "order_queue"}  # where the old entries in OLD live now
DESKS = KERNEL / "desks.py"


def bare_uses(source: str, rel: str) -> list[int]:
    """Line numbers that go around a desk. rel: which file this is (a few places are meant to have them)."""
    tree = ast.parse(source)
    in_host = rel == f"kernel/{HOST}.py"
    # the old entries moved out of workflow_host: the files they moved to must not use them by bare name either
    moved_host = in_host or rel in ("kernel/order_queue.py", "kernel/order_ops.py")
    hosts, makers, found = set(HOSTS), {"github_channel"}, []
    names = set()  # names for building a channel imported straight from github_channel
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            hosts |= {n.asname for n in node.names if n.asname and n.name.split(".")[-1] in HOSTS}
            makers |= {n.asname for n in node.names if n.asname and n.name.split(".")[-1] == "github_channel"}
            last = (getattr(node, "module", "") or "").split(".")[-1]
            if last in HOSTS:
                found += [node.lineno for n in node.names if n.name in OLD or n.name == "*"]
            if last == "github_channel":
                names |= {n.asname or n.name for n in node.names if n.name in MAKERS}
                if rel not in MAY_MAKE:
                    found += [node.lineno for n in node.names if n.name in MAKERS or n.name == "*"]
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and isinstance(node.value, ast.Name):
            # h = workflow_host: a later h.channel counts too (only one level of direct renaming is recognised)
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for known in (hosts, makers):
                if node.value.id in known:
                    known |= {x.id for x in targets if isinstance(x, ast.Name)}
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" \
                and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id in (*HOSTS, "github_channel"):
            found.append(node.lineno)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            v = node.value
            owner = v.id if isinstance(v, ast.Name) else v.attr if isinstance(v, ast.Attribute) else ""
            if node.attr in OLD and owner in hosts:
                found.append(node.lineno)
            elif node.attr in MAKERS and owner in makers and rel not in MAY_MAKE and not (
                    in_host and node.attr == "from_config"):
                found.append(node.lineno)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if (moved_host and node.id in OLD) or (node.id in names and rel not in MAY_MAKE):
                found.append(node.lineno)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and FILES.search(node.value):
            if not (in_host and node.value == "items.json"):
                found.append(node.lineno)
    return sorted(set(found))


class OnlyThroughADesk(unittest.TestCase):
    def test_kernel_code_takes_channels_and_items_from_a_desk(self):
        found = [f"{p.relative_to(REPO)}:{n}" for p in boundaries.sources(KERNEL, skip=(KERNEL / "vendor",))
                 if p != DESKS for n in bare_uses(p.read_text(), p.relative_to(REPO).as_posix())]
        self.assertEqual(found, [], "\nThese places go around a desk. A Run's Order uses desks.of_run(k, a), SIA's own uses "
                                    "desks.sia(k), then .gh or .items (ADR-0027).")

    def test_the_check_notices_every_way_around_a_desk(self):
        here = "kernel/picking.py"
        for bad in ("workflow_host.channel(k)", "f = workflow_host.Items", "kernel.workflow_host.next_item(k, g)",
                    "from kernel.workflow_host import Items", "from kernel import workflow_host as w\nw.channel(k)",
                    "w = workflow_host\nw.channel(k)", "getattr(workflow_host, 'chan' + 'nel')(k)",
                    "github_channel.from_config(raw, d)", "github_channel.GhGitHub(repo)",
                    "from kernel.github_channel import FakeGitHub as F", "g = github_channel\ng.Retrying(x)",
                    "p = d / 'items.json'", "p = d / 'state/github-todo.json'", "p = f'{d}/items.json'"):
            self.assertTrue(bare_uses(bad, here), bad)
        self.assertTrue(bare_uses("gh = channel(k)", "kernel/workflow_host.py"))
        self.assertTrue(bare_uses("github_channel.GhGitHub(r)", "kernel/workflow_host.py"))
        for fine in ("project_tree.channel(k, p)\nchannel(k, p)", "desks.sia(k).items.get(1)",
                     "agents.from_config(a)", "'note: items.json holds it'"):
            self.assertEqual(bare_uses(fine, here), [], fine)

    def test_a_desk_takes_no_channel_or_records_from_outside(self):
        for make in (desks.Desk, desks.sia):
            with self.assertRaises(TypeError):
                make(None, object())


if __name__ == "__main__":
    unittest.main()
