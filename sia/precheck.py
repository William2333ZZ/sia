"""交审前的确定性预检（工作项 #85；吸收清单单 5 的 L4/O6）。属于 SIA 可改部分。

改写自 Orca src/shared/automations/launch/automation-precheck.ts：命令退出码为 0、没超时、没出错才算通过；
其余一律不通过，并留下退出码、截断后的输出，不惊动后面的步骤。命令按参数列表直接执行，不经 shell。
本模块只提供"跑一个命令并判定"；编排方案在沙箱里能否启动子进程要先实测（单 5），所以这里还没接进 workflow.py。
"""

import shlex
import subprocess
import time

DEFAULT_TIMEOUT_SECONDS = 60
MAX_TIMEOUT_SECONDS = 600
MAX_OUTPUT_CHARS = 4000


def _clip(text: str) -> tuple:
    return text[:MAX_OUTPUT_CHARS], len(text) > MAX_OUTPUT_CHARS


def run(command: str, timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS, cwd=None) -> dict:
    timeout = max(1, min(int(timeout_seconds), MAX_TIMEOUT_SECONDS))
    started = time.time()
    result = {"command": command, "exit_code": None, "timed_out": False, "error": None,
              "stdout": "", "stderr": "", "stdout_truncated": False, "stderr_truncated": False}
    try:
        p = subprocess.run(shlex.split(command), capture_output=True, text=True, timeout=timeout, cwd=cwd)
        result["exit_code"] = p.returncode
        out, err = p.stdout, p.stderr
    except subprocess.TimeoutExpired as e:
        result["timed_out"] = True
        out, err = (e.stdout or b""), (e.stderr or b"")
        out = out.decode("utf-8", "replace") if isinstance(out, bytes) else out
        err = err.decode("utf-8", "replace") if isinstance(err, bytes) else err
    except (OSError, ValueError) as e:
        result["error"] = str(e)
        out = err = ""
    result["stdout"], result["stdout_truncated"] = _clip(out)
    result["stderr"], result["stderr_truncated"] = _clip(err)
    result["duration_ms"] = int((time.time() - started) * 1000)
    return result


def passed(result: dict) -> bool:
    return bool(result) and not result["timed_out"] and not result["error"] and result["exit_code"] == 0


def failure_text(result: dict) -> str:
    if result["timed_out"]:
        return "预检超时。"
    if result["error"]:
        return f"预检没能运行：{result['error']}"
    return f"预检退出码是 {result['exit_code']}。"
