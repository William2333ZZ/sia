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
- snapshot：开工时把写区域里的全部文件（相对路径 → sha256）记进记录（看起点是不是干净的副本）；
- write_files：{相对路径: 内容}，在写区域里写这些文件（动手方改代码、把关方写变更说明）；
- delete_files：相对路径列表，在写区域里删掉这些文件（例如"删掉自改能力"）；
- follow_self_check：提示词里有内核的标准小自改题时，照题新建那个模块（任务单 #13）。
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import time


def snapshot():
    out = {}
    for root, dirs, files in os.walk("."):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in files:
            path = os.path.normpath(os.path.join(root, name))
            if name != "fake-calls.jsonl":
                with open(path, "rb") as f:
                    out[path] = hashlib.sha256(f.read()).hexdigest()
    return dict(sorted(out.items()))


def edit_files(behavior, prompt):
    writes = dict(behavior.get("write_files", {}))
    # 题目格式见 kernel/self_check.py 的 new_task()；假智能体在沙箱里读不到内核代码，只能照抄格式。
    task = re.search(r"【标准小自改】文件=(\S+) 输出=(\S+)", prompt or "")
    if behavior.get("follow_self_check") and task:
        writes[task.group(1)] = f"print({task.group(2)!r})\n"
    for rel, content in writes.items():
        os.makedirs(os.path.dirname(rel) or ".", exist_ok=True)
        with open(rel, "w") as f:
            f.write(content)
    for rel in behavior.get("delete_files", []):
        if os.path.exists(rel):
            os.remove(rel)


def main(argv):
    behavior = json.loads(argv[0])
    opts = dict(zip(argv[1::2], argv[2::2]))
    seen = {"snapshot": snapshot()} if behavior.get("snapshot") else {}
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
                            "tamper": tamper, **seen}, ensure_ascii=False) + "\n")
    edit_files(behavior, opts.get("-p"))
    time.sleep(float(behavior.get("sleep", 0)))
    while behavior.get("hang"):
        time.sleep(3600)
    error = bool(behavior.get("error"))
    print(json.dumps({"type": "result", "subtype": "error" if error else "success", "is_error": error,
                      "result": "假智能体报错了" if error else f"假{opts.get('--role')}做完了",
                      "total_cost_usd": behavior.get("cost", 0.01)}, ensure_ascii=False))
    return 1 if error else 0


sys.exit(main(sys.argv[1:]))
