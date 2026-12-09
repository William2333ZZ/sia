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

编排方案（任务单 #14）用到的行为：
- items：{工作项编号: 行为}，按会话第一条提示词里的"工作项 #N"选用（没有就用外层行为）；
- turns：[第 1 轮的行为, 第 2 轮的, ...]，按本角色在这个区域里已完成的轮数取一项（用完后重复最后一项）；
- skills：{技能名: [第 1 次调用的行为, ...]}，技能名取自提示词开头的 `/mattpocock-skills:<技能名>`；
  以上几层依次合并；
- ask：问题文字。写到约定位置 .sia/question.md 后结束本轮；内核用 `--resume <会话>`
  把回答交回时，同一会话接着做这一轮的其余行为（不再提问）。`--resume` 时如果没有待答的
  问题，就是同一会话里的新一轮；
- files：{相对路径: 内容}，写进自己的区域；commit：提交说明，写完后在区域里 git 提交；
- result：写到 .sia/result.json 的结构化结论（编排方案据此决定下一步）。
会话存在自己的配置目录（$HOME/.fake-sessions/），续接会话时内核复用同一个配置目录。
"""

import json
import os
import re
import subprocess
import sys
import time
import uuid

SKILL_PREFIX = "/mattpocock-skills:"


def _skill(prompt):
    if not prompt.startswith(SKILL_PREFIX):
        return ""
    return prompt[len(SKILL_PREFIX):].split(None, 1)[0] if len(prompt) > len(SKILL_PREFIX) else ""


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False)


def workflow(behavior, opts):
    """按工作项、轮次、技能取本次的行为，处理提问与续接会话。

    返回 (合并后的行为, 会话, 是否刚提问, 是否在回答上次的问题)。"""
    sessions = os.path.join(os.environ.get("HOME", "."), ".fake-sessions")
    resume = opts.get("--resume")
    counters = _load(".sia/fake-counters.json", {})
    answering = False
    if resume:
        sess = _load(os.path.join(sessions, resume + ".json"), None)
        if sess is None:
            raise SystemExit("假智能体：找不到要续接的会话 " + resume)
        answering = bool(sess.pop("pending", None))
    else:
        m = re.search(r"工作项 #(\d+)", opts.get("-p", ""))
        sess = {"id": uuid.uuid4().hex, "prompts": [], "item": m.group(1) if m else None}
    if not answering:
        skill = _skill(opts.get("-p", ""))
        sess.update(skill=skill, index=counters.get(skill, 0), turn=counters.get("#turns", 0))
    skill, index, turn = sess["skill"], sess["index"], sess["turn"]
    sess["prompts"].append(opts.get("-p"))
    behavior = behavior.get("items", {}).get(sess["item"] or "", behavior)
    merged = {k: v for k, v in behavior.items() if k not in ("skills", "turns", "items")}
    for script, i in ((behavior.get("turns"), turn), (behavior.get("skills", {}).get(skill), index)):
        if script:
            merged.update(script[min(i, len(script) - 1)])
    asked = bool(merged.get("ask")) and not answering
    if asked:
        sess["pending"] = True
    if asked:
        os.makedirs(".sia", exist_ok=True)
        with open(".sia/question.md", "w") as f:
            f.write(merged["ask"])
    else:
        for rel, content in (merged.get("files") or {}).items():
            os.makedirs(os.path.dirname(rel) or ".", exist_ok=True)
            with open(rel, "w") as f:
                f.write(content)
        if merged.get("commit"):
            git = ["git", "-c", "user.name=fake", "-c", "user.email=fake@sia.invalid"]
            subprocess.run(git + ["add", "-A"], check=True, capture_output=True)
            subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", merged["commit"]],
                           check=True, capture_output=True)
        if "result" in merged:
            _save(".sia/result.json", merged["result"])
        counters[skill] = index + 1
        counters["#turns"] = turn + 1
        _save(".sia/fake-counters.json", counters)
    _save(os.path.join(sessions, sess["id"] + ".json"), sess)
    return merged, sess, asked, answering


def main(argv):
    behavior = json.loads(argv[0])
    opts = dict(zip(argv[1::2], argv[2::2]))
    behavior, sess, asked, answering = workflow(behavior, opts)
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
                            "tamper": tamper, "skill": sess["skill"], "session": sess["id"],
                            "resumed": opts.get("--resume"), "asked": asked, "answering": answering,
                            "turn": sess["turn"], "item": sess["item"],
                            "session_prompts": sess["prompts"]}, ensure_ascii=False) + "\n")
    time.sleep(float(behavior.get("sleep", 0)))
    while behavior.get("hang"):
        time.sleep(3600)
    error = bool(behavior.get("error"))
    print(json.dumps({"type": "result", "subtype": "error" if error else "success", "is_error": error,
                      "result": "假智能体报错了" if error else
                      ("我有一个问题，写在 .sia/question.md" if asked else f"假{opts.get('--role')}做完了"),
                      "session_id": sess["id"],
                      "total_cost_usd": behavior.get("cost", 0.01)}, ensure_ascii=False))
    return 1 if error else 0


sys.exit(main(sys.argv[1:]))
