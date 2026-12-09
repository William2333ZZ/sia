"""测试夹具：任务单 #12 的占位编排方案（动手方做一遍，把关方看一遍，就结束）。

内核骨架的测试（tests/test_kernel_skeleton.py）用它，好让那些测试只看内核的约束线，
不受真正的编排方案（sia/workflow.py）怎么安排步骤的影响。内核把这个目录复制成 sia 包运行。

这是任务单 #12 留下的最薄占位，只为了让内核的约束线有东西可跑。真正的"已有项目"
编排方案（grill-with-docs → implement / to-spec → to-tickets → implement，code-review，
提问通道，退回修复）由任务单 #14 在这里实现。

由内核在沙箱里运行：从标准输入读 {"request", "history"}，向标准输出写一行
{"next": {"role", "prompt"}} 或 {"done": {"ok", "summary"}}。
"""

import json
import sys

from sia import domain


def decide(request: str, history: list[dict]) -> dict:
    work = domain.brief(request)
    if not history:
        return {"next": {"role": "implementer", "prompt": work}}
    if len(history) == 1:
        return {"next": {"role": "reviewer",
                         "prompt": work + "\n请检查实现区里的改动，找出不该通过的理由。"}}
    return {"done": {"ok": all(h["ok"] for h in history),
                     "summary": "动手方做完了，把关方也看过了（占位编排方案，任务单 #14 会替换）。"}}


if __name__ == "__main__":
    msg = json.load(sys.stdin)
    print(json.dumps(decide(msg["request"], msg["history"]), ensure_ascii=False))
