"""编排方案的入口：由内核在沙箱里运行（任务单 #12 的协议，#14 扩充）。

从标准输入读内核给的 {"mode", "request", "item", "history"}，向标准输出写一行下一步：
{"next": {...}}、{"kernel": {...}} 或 {"done": {...}}。怎么决定见 sia/workflow.py。

编排方案定义（格式见 sia/definition.py）：命令行给 --definition 加定义文件路径，或在输入里带 "definition" 对象；
或给 --domain <领域名> 加 --line <Line 键>（--line 缺省为 default，--domain 缺省为"改进 SIA 自身"）按领域取；
都没有就用默认定义。
输入里有 "line"（内核放进现场的 Line 包，见 sia/linepackage.py）时一律按它走，命令行和输入里的别的定义不起作用；包读不了或不合格同样报错、退出码 2。定义不合格式时在这里报错、退出码 2，不往下走。
"""

import json
import sys
from pathlib import Path

from sia import definition, domain, workflow


def _parse_args(args: list[str]) -> dict:
    """只认 --definition <路径>，或 --domain/--line 各带一个值（可只写其一）；二者不能同时出现，其余一律报错。"""
    opts: dict = {}
    if args and not args[0].startswith("--"):
        # 内核用 -c 启动时 argv[1] 是 SIA 代码目录：只跳过确实存在的目录，其余位置参数一律报错
        if not Path(args[0]).is_dir():
            raise definition.DefinitionError(f"不认识的位置参数“{args[0]}”（定义文件要用 --definition <路径> 指定）")
        args = args[1:]
    if len(args) % 2:
        raise definition.DefinitionError(f"参数“{args[-1]}”后面没有跟值")
    for k, v in zip(args[::2], args[1::2]):
        if k not in ("--definition", "--domain", "--line"):
            raise definition.DefinitionError(f"不认识的参数“{k}”（只认 --definition、--domain、--line）")
        if k in opts:
            raise definition.DefinitionError(f"参数“{k}”写了不止一次")
        if v.startswith("--"):
            raise definition.DefinitionError(f"参数“{k}”后面没有跟值（看到的是“{v}”）")
        opts[k] = v
    if "--definition" in opts and len(opts) > 1:
        raise definition.DefinitionError("--definition 不能和 --domain、--line 同时写")
    return opts


def main(argv: list[str], stdin, stdout, stderr) -> int:
    msg = json.load(stdin)
    try:
        opts = _parse_args(argv[1:])
        if "line" in msg:
            path = None  # 按现场里的 Line 包走：定义由 workflow.decide 从 line.dir 读，读不了就报错，不改走别的 Line
        elif "--domain" in opts or "--line" in opts:
            path = domain.line_path(opts.get("--domain", domain.NAME), opts.get("--line", domain.DEFAULT_LINE))
        else:
            path = opts.get("--definition")
        if path is not None:
            defn = definition.load(str(path))
            definition.check_executable(defn)
            definition.check_roles_wired(defn, str(path))
        elif "line" in msg or "--domain" in opts or "--line" in opts:
            defn = None  # 默认领域的默认 Line；输入里有 line 时见上
        elif "definition" in msg:
            defn = definition.parse(msg["definition"])
            definition.check_roles_present(defn)
        else:
            defn = None
        out = workflow.decide(msg, defn)
    except (definition.DefinitionError, domain.DomainError) as e:
        print(f"编排方案定义不能运行：{e}", file=stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False), file=stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv, sys.stdin, sys.stdout, sys.stderr))
