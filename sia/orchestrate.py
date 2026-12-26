"""编排方案的入口：由内核在沙箱里运行（任务单 #12 的协议，#14 扩充）。

从标准输入读内核给的 {"mode", "request", "item", "history"}，向标准输出写一行下一步：
{"next": {...}}、{"kernel": {...}} 或 {"done": {...}}。怎么决定见 sia/workflow.py。

输入里有 "line"（内核放进现场的 Line 包，见 sia/linepackage.py）时一律按它走；没有就用默认 Line。
Line 包读不了或不合格在这里报错、退出码 2，不往下走。命令行只允许内核启动时带上的代码目录那一个位置参数。
"""

import json
import sys
from pathlib import Path

from sia import definition, workflow


def _check_args(args: list[str]) -> None:
    """只允许内核用 -c 启动时带上的那个代码目录；其余位置参数、选项一律报错。"""
    if args and not args[0].startswith("--"):
        # 内核用 -c 启动时 argv[1] 是 SIA 代码目录：只跳过确实存在的目录，其余位置参数一律报错
        if not Path(args[0]).is_dir():
            raise definition.DefinitionError(f"不认识的位置参数“{args[0]}”")
        args = args[1:]
    if args:
        raise definition.DefinitionError(f"不认识的参数“{args[0]}”：编排方案不再从命令行取 Line，按现场里的 Line 包或默认 Line 走")


def main(argv: list[str], stdin, stdout, stderr) -> int:
    msg = json.load(stdin)
    try:
        _check_args(argv[1:])
        out = workflow.decide(msg)
    except definition.DefinitionError as e:
        print(f"编排方案定义不能运行：{e}", file=stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False), file=stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv, sys.stdin, sys.stdout, sys.stderr))
