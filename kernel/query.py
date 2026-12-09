"""内核的只读查询接口（受保护的内核，规格 #1"内核的只读查询接口"；任务单 #13）。

SIA 可改部分（包括 SIA 以后自己写的命令）不能直接打开内核存储，只能经这里取数据。
- 返回的字段由内核固定：版本号、换上时间、变更说明摘要、花费、是否为当前运行版本。
  以后要加字段，走内核变更申请。
- 只返回数据：不返回任何文件位置；结果是不可改的对象（元组 + 冻结的数据类），
  改它也碰不到版本库。
- 没有任何写操作；读的时候也不新建任何文件。
- 考题库、判分细节（包括防砖化检查的题目）、上限配置、放行清单都不在查询范围内。

SIA 的代码在沙箱里运行，碰不到内核的 Python 对象，所以跨进程时内核用 as_json() 把结果
作为一段 JSON 交给它（怎样把 SIA 自己的命令接到命令行上，不属于任务单 #13，见 version_flow 说明）。
"""

from __future__ import annotations

import json as _json
from dataclasses import asdict as _asdict, dataclass as _dataclass
from pathlib import Path as _Path

from kernel import versions as _versions
from kernel.records import brief as _brief


@_dataclass(frozen=True)
class VersionInfo:
    version: int        # 版本号
    installed_at: str   # 换上时间（ISO 8601，带时区）
    summary: str        # 变更说明摘要（第一行有内容的话，最多 80 字）
    cost_usd: str       # 这一版花了多少美元（含防砖化检查），十进制字符串
    current: bool       # 是否为当前运行版本


def _summary(note: str) -> str:
    for line in note.splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return _brief(line, 80)
    return ""


def versions(home) -> tuple[VersionInfo, ...]:
    """按版本号从小到大，列出 SIA 的所有版本。home 是 SIA 主目录。"""
    store = _versions.VersionStore(_Path(home) / "kernel")
    current = store.current()
    out = []
    for n in store.numbers():
        m = store.meta(n)
        out.append(VersionInfo(n, str(m["installed_at"]), _summary(str(m.get("change_note", ""))),
                               str(m.get("cost_usd", "0")), n == current))
    return tuple(out)


def as_json(home) -> str:
    """同上，以 JSON 文本给出（交给沙箱里的进程用）。"""
    return _json.dumps([_asdict(v) for v in versions(home)], ensure_ascii=False)
