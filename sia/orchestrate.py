"""编排方案的入口：由内核在沙箱里运行（任务单 #12 的协议，#14 扩充）。

从标准输入读内核给的 {"mode", "request", "item", "history"}，向标准输出写一行下一步：
{"next": {...}}、{"kernel": {...}} 或 {"done": {...}}。怎么决定见 sia/workflow.py。

编排方案定义（格式见 sia/definition.py）：命令行给 --definition 加定义文件路径，或在输入里带 "definition" 对象；
或给 --domain <领域名> 加 --line <Line 键>（--line 缺省为 default，--domain 缺省为"改进 SIA 自身"）按领域取；
都没有就用默认定义。定义不合格式时在这里报错、退出码 2，不往下走。
"""

import json
import sys

from sia import definition, domain, workflow


def main(argv: list[str], stdin, stdout, stderr) -> int:
    msg = json.load(stdin)
    try:
        opts = dict(zip(argv[1::2], argv[2::2]))
        if "--domain" in opts or "--line" in opts:
            path = domain.line_path(opts.get("--domain", domain.NAME), opts.get("--line", domain.DEFAULT_LINE))
        else:
            path = opts.get("--definition")
        if path is not None:
            defn = definition.load(str(path))
            definition.check_executable(defn)
            definition.check_roles_wired(defn, str(path))
        elif "--domain" in opts or "--line" in opts:
            defn = None  # 默认领域的默认 Line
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
