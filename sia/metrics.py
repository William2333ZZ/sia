"""按流程汇总的指标（工作项 #85；吸收清单单 8 的 L9/L7）。属于 SIA 可改部分。

改写自 LoopForge internal/evolution/replay.go（RunScore）和 sop_metrics.go（SummarizeSOPRuns）：
一次运行分三级——一次做成（clean）、退回后做成（reworked）、失败（failed）；一次成功率 = clean / 已结束的运行数。
未知不当成 0：用量缺失的运行不进平均，另报覆盖率（来自 docs/token-pricing.md 的"不把未知显示成免费"）。

输入：运行列表，每项 {"status": "succeeded|failed|cancelled|running", "reworks": 退回次数,
"tokens": 数字或 None, "duration_s": 数字或 None}。数据从哪来见单 9（内核的只读查询接口）。
"""

import math

CLEAN, REWORKED, FAILED = "clean", "reworked", "failed"


def _number(v) -> bool:
    """已知的数值：排除 bool（True 不是 1）和 NaN/无穷。"""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def grade(run: dict):
    """已结束的运行返回 clean / reworked / failed；还没结束返回 None。"""
    status = run.get("status")
    if status == "succeeded":
        reworks = run.get("reworks", 0)
        if not (isinstance(reworks, int) and not isinstance(reworks, bool) and reworks >= 0):
            raise ValueError(f"reworks 必须是不小于 0 的整数，收到 {reworks!r}")
        return REWORKED if reworks > 0 else CLEAN
    if status in ("failed", "cancelled"):
        return FAILED
    return None


def _known_avg(values):
    known = [v for v in values if _number(v)]
    return (round(sum(known) / len(known), 1) if known else None), len(known)


def summarize(runs: list) -> dict:
    """数据从外面进来的入口：已成功的运行的 reworks 不合格就抛 ValueError（不静默算错）；
    tokens / duration_s 不是有限数值（None、bool、NaN、字符串）一律当作未知，不进平均。"""
    graded = [(r, grade(r)) for r in runs]
    done = [(r, g) for r, g in graded if g]
    n = len(done)
    clean = sum(1 for _, g in done if g == CLEAN)
    tokens, token_known = _known_avg(r.get("tokens") for r, _ in done)
    duration, _ = _known_avg(r.get("duration_s") for r, _ in done)
    return {
        "runs": n,
        "clean": clean,
        "reworked": sum(1 for _, g in done if g == REWORKED),
        "failed": sum(1 for _, g in done if g == FAILED),
        "clean_rate": round(clean / n, 4) if n else None,
        "avg_tokens": tokens,
        "token_coverage": round(token_known / n, 4) if n else None,
        "avg_duration_s": duration,
    }
