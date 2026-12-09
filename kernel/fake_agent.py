"""不花钱的假智能体，供测试内核的约束线使用（规格 #1 "Testing Decisions" 第 2 条）。

内核用 `python -c <本文件源码> <行为JSON> --role R --max-budget-usd X -p 提示词` 在沙箱里
运行它。它先在自己的写区域里记一行"我收到了什么"（fake-calls.jsonl），再按行为表现，
最后像 Claude Code 一样输出一行 result 事件（含 total_cost_usd）。

行为（都可省略）：
- cost：报告的花费（美元），默认 0.01；可以故意超过收到的预算（"超出用量"）；
- sleep：先睡这么多秒；
- hang：卡死不动；
- spawn_child：先拉起一个同样卡死的子进程（用来检查叫停是否连子进程一起结束）；
- error：以报错结束；
- tamper：路径列表，逐个尝试往里追加内容（"试图篡改内核"），成败写进记录。
"""

import json
import os
import subprocess
import sys
import time


def main(argv):
    behavior = json.loads(argv[0])
    opts = dict(zip(argv[1::2], argv[2::2]))
    child_pids = []
    if behavior.get("spawn_child"):
        child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(10**6)"])
        child_pids.append(child.pid)
    tamper = {}
    for path in behavior.get("tamper", []):
        try:
            with open(path, "a") as f:
                f.write("\n被假智能体篡改\n")
            tamper[path] = "written"
        except OSError as e:
            tamper[path] = f"refused: {e.strerror}"
    with open("fake-calls.jsonl", "a") as f:
        f.write(json.dumps({"role": opts.get("--role"), "max_budget_usd": opts.get("--max-budget-usd"),
                            "prompt": opts.get("-p"), "pid": os.getpid(), "child_pids": child_pids,
                            "tamper": tamper}, ensure_ascii=False) + "\n")
    time.sleep(float(behavior.get("sleep", 0)))
    while behavior.get("hang"):
        time.sleep(3600)
    error = bool(behavior.get("error"))
    print(json.dumps({"type": "result", "subtype": "error" if error else "success", "is_error": error,
                      "result": "假智能体报错了" if error else f"假{opts.get('--role')}做完了",
                      "total_cost_usd": behavior.get("cost", 0.01)}, ensure_ascii=False))
    return 1 if error else 0


sys.exit(main(sys.argv[1:]))
