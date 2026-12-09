"""SIA 命令行（内核部分）：开始一次尝试、叫停、续做、放弃、查看交付记录。

    sia --home <SIA 主目录> run "<改进需求>"   开始一次尝试，跑完（或停下）才返回
    sia --home <SIA 主目录> stop               叫停正在进行的尝试（另开一个终端执行）
    sia --home <SIA 主目录> resume             续做停在半路的尝试（仍算同一次，花费合并）
    sia --home <SIA 主目录> abandon            放弃停在半路的尝试（现场保留）
    sia --home <SIA 主目录> status             看交付记录的大白话摘要
    sia --home <SIA 主目录> approve <编号>...   决定方批准并锁定工作项（GitHub 上的 issue）
    sia --home <SIA 主目录> serve              持续运行：按依赖关系做完所有已批准的工作，然后停下报告
    sia --home <SIA 主目录> rollback <版本号>   把运行版本退回到任一旧版本（旧版本都保留）
    sia --home <SIA 主目录> <别的词> ...        SIA 自己的命令：由运行版本在沙箱里执行（ADR-0015）

也可以用环境变量 SIA_HOME 代替 --home。
退出状态：0 完成，1 失败，2 被拒绝（例如上限没填），3 停在半路（叫停或到上限）。
"""

from __future__ import annotations

import argparse
import os

from kernel import own_commands, version_flow
from kernel.supervisor import Kernel


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="sia", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--home", default=os.environ.get("SIA_HOME"), required="SIA_HOME" not in os.environ,
                   help="SIA 主目录（内核配置、交付记录和工作区都在这里）")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="开始一次尝试").add_argument("request", help="一句话的改进需求")
    for name in ("stop", "resume", "abandon", "status", "serve"):
        sub.add_parser(name)
    sub.add_parser("approve", help="决定方批准并锁定工作项").add_argument("numbers", nargs="+", type=int)
    sub.add_parser("rollback", help="退回到任一旧版本").add_argument("version", help="版本号，例如 1")
    handed = own_commands.handoff(argv, sub.choices)  # 内核自带的命令先认，其余交给 SIA
    if handed is not None:
        return handed
    args = p.parse_args(argv)
    kernel = Kernel(args.home)
    if args.cmd == "run":
        code, report = kernel.run(args.request)
    elif args.cmd == "approve":
        code, report = kernel.approve(args.numbers)
    elif args.cmd == "rollback":
        code, report = version_flow.rollback(kernel, args.version)
    else:
        code, report = getattr(kernel, args.cmd)()
    print(report, flush=True)
    return code
