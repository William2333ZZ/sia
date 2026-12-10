"""一张桌子：一个工作项队列要用的东西绑在一起——GitHub 通道、批准与锁定的记录、待补做清单（ADR-0027）。

工作项在各处只是一个数字；有了第二个仓库，同一个数字就是两张单。所以凡是按编号认单的代码都先拿到桌子，
再从桌子上取通道和记录，不各拿各的：拿一个仓库的编号去动另一个仓库的单，写法上就做不到。
kernel/ 里别处不许绕过桌子（tests/test_desks.py 守着）。现在只有 SIA 自己的一张。
"""

from __future__ import annotations

from functools import cached_property
from pathlib import Path


class Desk:
    """gh 第一次用到时才建，建不出来就抛 ConfigError；建成以后这张桌子一直用同一个。"""

    def __init__(self, k, gh=None) -> None:
        self.k = k
        if gh is not None:  # 手上已经有这张桌子的通道（派活进程一直用同一个）
            self.gh = gh

    @cached_property
    def gh(self):
        from kernel import workflow_host  # 避免循环导入
        return workflow_host.channel(self.k)

    @cached_property
    def items(self):
        from kernel import workflow_host
        return workflow_host.Items(self.k.kernel_dir)

    @property
    def todo_file(self) -> Path:
        return self.k.kernel_dir / "state" / "github-todo.json"


def sia(k, gh=None) -> Desk:
    """SIA 自己的桌子。"""
    return Desk(k, gh)


def of_run(k, a: dict) -> Desk:
    """这次 Run 的工作项在哪张桌子上。"""
    return sia(k)
