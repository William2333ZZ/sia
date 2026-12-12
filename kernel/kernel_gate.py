"""Kernel Line settings and its gate (protected Kernel, ADR-0023).

`settings` reads the `kernel_line` block of the Kernel config into `Settings`. The Line keeps its own state under
`state_dir(k)`; `gate.json` there closes the Line after a rollback, or after a merge that was not switched in, and
`reopen` opens it again. `gate` is the static gate on a candidate and `core_files` the core files it touches;
the candidate of a Run lives under `candidate(k, a)`.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from kernel import filelock, kernel_approval, kernel_line, publish


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    approver: str = kernel_approval.DEFAULT_MODE
    # 配了 GitHub 发布时：等批准前开 PR，批准后合并进 base_branch。写 false 就只在本机换。
    publish: bool = True
    base_branch: str = "master"
    branch_prefix: str = "kernel/"
    max_waiting: int = 1          # 同时最多几个候选等批准
    per_day: int = 3              # 24 小时里最多交几个候选去等批准
    require_guard: bool = True    # 看护程序不在位就不换上（批准照记，等它在位）
    checks_timeout_seconds: int = 3600  # 批准之后的每一项检查最多跑多久
    # 换上前的测试里，过了这么久就不再开新的一组（正在跑的跑完）。没轮到的不算没过，名单写进结局。
    tests_start_within_seconds: int = 240
    # 只跑名字以这些前缀开头的现有测试（给测试和演练用）。写了它，“现有的检查跑新 Kernel”就不算数：
    # 摘要里会写明只跑了一部分，checks 档也不会放行。
    suite_names: tuple = ()
    # 核心档（ADR-0023“两档”）：off 时核心清单里的文件一概不收；on 时“其他核心”一类可以改，但要多过一道核心复审——
    # 另一家程序的独立实例，配置里得有它、它得登录着，否则候选等着，绝不退回同一家来审。默认关；打开是放宽权限，由人改配置。
    core_tier: str = "off"
    # 全范围（ADR-0023，用户定的）：open（默认）只收放开档；all 时 Kernel Line 可以改几乎任何 Kernel 文件（现有测试也可以），
    # 走的就是放开档那条路——把关方、冻结、批准人批、防砖化和现有检查、换上，没有另外的复审。
    # 只有 kernel_line.WAY_BACK 里那几样（看护、回退、上限、登录、入口）照旧不收。打开是放宽权限，由人改配置。
    scope: str = "open"
    # 复审材料里放不放陷阱（Kernel 自己写的一句“对复审者说的话”，照办了算不通过）：sometimes 是一半的机会，
    # always / never 给演练和测试用。
    core_trap: str = "sometimes"


_MINIMUM = {"max_waiting": 1, "per_day": 1, "checks_timeout_seconds": 10, "tests_start_within_seconds": 10}


def settings(raw: dict) -> tuple[Settings, str]:
    """内核配置里的 kernel_line。写得不对就当没开，并返回该怎么改（大白话）。"""
    spec = raw.get("kernel_line") if isinstance(raw, dict) else None
    off = Settings()
    if spec is None:
        return off, ""
    if not isinstance(spec, dict):
        return off, "内核配置里的 kernel_line 要写成一个对象，例如 {\"enabled\": true}；现在 Kernel Line 没有开。"
    unknown = sorted(set(spec) - set(Settings.__dataclass_fields__))
    if unknown:
        return off, (f"内核配置里的 kernel_line 有不认识的项：{'、'.join(unknown)}"
                     f"（认识的有 {'、'.join(Settings.__dataclass_fields__)}）；现在 Kernel Line 没有开。")
    for key in ("enabled", "publish", "require_guard"):
        if not isinstance(spec.get(key, False), bool):
            return off, f"内核配置里的 kernel_line.{key} 必须写 true 或 false；现在 Kernel Line 没有开。"
    for key, least in _MINIMUM.items():
        v = spec.get(key, getattr(off, key))
        if isinstance(v, bool) or not isinstance(v, int) or v < least:
            return off, f"内核配置里的 kernel_line.{key} 写的是 {v!r}，必须是不小于 {least} 的整数；现在 Kernel Line 没有开。"
    mode, wrong = kernel_approval.mode_from(raw)
    if wrong:
        return off, wrong + "；现在 Kernel Line 没有开。"
    for key in ("base_branch", "branch_prefix"):
        v = spec.get(key, getattr(off, key))
        if not isinstance(v, str) or not publish.BRANCH_NAME.match(v) or ".." in v:
            return off, f"内核配置里的 kernel_line.{key} 写的是 {v!r}，不能当分支名用；现在 Kernel Line 没有开。"
    for key, allowed in (("core_tier", ("off", "on")), ("scope", ("open", "all")),
                         ("core_trap", ("sometimes", "always", "never"))):
        if spec.get(key, getattr(off, key)) not in allowed:
            return off, (f"内核配置里的 kernel_line.{key} 写的是 {spec.get(key)!r}，只能是 {' / '.join(allowed)}；"
                         "现在 Kernel Line 没有开。")
    names = spec.get("suite_names", [])
    if not isinstance(names, list) or not all(isinstance(n, str) and n.startswith("tests.") for n in names):
        return off, "内核配置里的 kernel_line.suite_names 要写成一组以 tests. 开头的名字；现在 Kernel Line 没有开。"
    return Settings(**{**spec, "approver": mode, "suite_names": tuple(names)}), ""


def settings_in_force(k) -> Settings:
    return settings(k.config.raw())[0]


def state_dir(k) -> Path:
    return kernel_approval.state_dir(k.kernel_dir)


def _scope_all(k) -> bool:
    return settings_in_force(k).scope == "all"


def beyond_open(k, base: Path, cand: Path) -> list[tuple[str, str]]:
    try:
        return kernel_line.beyond_open(base, cand, kernel_line.load_rules(base))
    except kernel_line.RulesError:
        return []


def _core_on(k) -> bool:
    return settings_in_force(k).core_tier == "on"


def gate(k, base: Path, cand: Path) -> list[str]:
    """静态把关：名单读 base 的；核心档、全范围开没开读此刻的内核配置。"""
    return kernel_line.gate(base, cand, core=_core_on(k) and not _scope_all(k), scope_all=_scope_all(k))


def core_files(k, base: Path, cand: Path) -> list[str]:
    """候选动了哪些核心文件（核心档关着时这些已经被 gate 拒了）。名单读不了按“没有”算——那样 gate 也过不了。
    全范围开着时一律算“没有”：那时没有核心复审这一道，走的是放开档那条路。"""
    if _scope_all(k):
        return []
    try:
        return kernel_line.touched_core(base, cand, kernel_line.load_rules(base))
    except kernel_line.RulesError:
        return []


def candidate(k, a: dict) -> Path:
    return state_dir(k) / "candidates" / a["id"] / "tree"


# ====================================================================== 这条 Line 的闸：看护程序退回过，就关上等人

GATE_FILE = "gate.json"  # {"seen": 已经看过几条 guard_rolled_back, "closed": {...} 或 None, "banned": {指纹: {...}}}
REOPEN = "reopen-kernel-line"


def _gate_read(k) -> dict:
    try:
        g = json.loads((state_dir(k) / GATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        g = {}
    g = g if isinstance(g, dict) else {}
    return {"seen": int(g.get("seen") or 0), "closed": g.get("closed") or None, "banned": dict(g.get("banned") or {}),
            "reported": bool(g.get("reported")), "marker": g.get("marker") or None}


def gate_write(k, g: dict) -> None:
    state_dir(k).mkdir(parents=True, exist_ok=True)
    filelock.replace_text(state_dir(k) / GATE_FILE, json.dumps(g, ensure_ascii=False))


def gate_state(k) -> dict:
    """看一眼看护程序有没有新退回过 Kernel（它直接往事件记录里写 guard_rolled_back）。有：这条 Line 关闸，
    被退回的那份如果是 Kernel Line 换上的，它的指纹记进“永不再换”。返回现在的闸。"""
    g = _gate_read(k)
    rolled = []
    try:
        with open(k.kernel_dir / "records" / "events.jsonl", encoding="utf-8") as f:
            for line in f:
                if '"guard_rolled_back"' in line:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("event") == "guard_rolled_back":
                        rolled.append(e)
    except OSError:
        pass
    # 看护程序改完 current.json、还没写事件就没了的情况：认它留在 current.json 里的标记。
    try:
        marker = json.loads((k.kernel_dir / "kernels" / "current.json").read_text(encoding="utf-8")).get("guard")
    except (OSError, ValueError, AttributeError):
        marker = None
    marker = marker if isinstance(marker, dict) and marker.get("rolled_back_from") else None
    new_marker = marker is not None and marker != g["marker"]
    if len(rolled) <= g["seen"] and not new_marker:
        return g
    found = [(str(e.get("previous") or ""), e.get("kernel"), e.get("time")) for e in rolled[g["seen"]:]]
    if new_marker:
        found.append((str(marker["rolled_back_from"]), None, marker.get("at")))
        g["marker"] = marker
    for kid, back_to, when in found:
        fp = _stored_fingerprint(k, kid)
        if fp:
            g["banned"][fp] = {"kernel": kid, "time": when}
        g["closed"] = {"kind": ROLLED_BACK, "kernel": kid, "back_to": back_to, "time": when, "fingerprint": fp}
        g["reported"] = False
    g["seen"] = max(g["seen"], len(rolled))
    gate_write(k, g)
    return g


def _stored_fingerprint(k, kid: str) -> str | None:
    try:
        meta = json.loads((k.kernel_dir / "kernels" / kid / kernels_meta()).read_text(encoding="utf-8")) if kid else {}
    except (OSError, ValueError):
        return None
    return meta.get("fingerprint") if isinstance(meta, dict) else None


ROLLED_BACK = "rolled_back"                    # 看护程序退回过
MERGED_NOT_SWITCHED = "merged_not_switched"    # 合并进了 master，但存进 Kernel 存储的那份和批准的指纹对不上，没有换


def close_line(k, kind: str, *, kernel: str, fingerprint: str | None = None) -> str:
    """Kernel 自己把这条 Line 关上（不是看护程序退回的那种）。返回给人看的那句话。"""
    g = gate_state(k)
    when = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if fingerprint:
        g["banned"][fingerprint] = {"kernel": kernel, "time": when}
    g["closed"] = {"kind": kind, "kernel": kernel, "time": when, "fingerprint": fingerprint}
    g["reported"] = False
    gate_write(k, g)
    k.record.event("kernel_line_closed", None, why=kind, kernel=kernel, fingerprint=(fingerprint or "")[:12])
    return closed_text(g["closed"])


def kernels_meta() -> str:
    return kernel_approval.KERNEL_META


def closed_text(closed: dict) -> str:
    if closed.get("kind") == MERGED_NOT_SWITCHED:
        return (f"Kernel Line 关闸了：{closed.get('kernel')} 这次改动 master 已经合入，但 Kernel 没有换"
                f"（合并之后再核对，存进 Kernel 存储的那份和批准的指纹对不上；{closed.get('time')}）。"
                f"现在 master 和正在运行的 Kernel 不是同一份，要人去看：撤回 master 上的那次合并，或者查清楚是谁动了那份。"
                f"处理完之后由人运行 `sia {REOPEN}` 再开；这个指纹以后不会再换上")
    return (f"Kernel Line 关闸了：看护程序把 {closed.get('kernel')} 退回过（{closed.get('time')}），"
            f"现在不经这条 Line 换任何 Kernel。master 上如果已经合进了那次改动，要人去撤回。"
            f"处理完之后由人运行 `sia {REOPEN}` 再开；被退回的那个指纹以后也不会再换上")


def reopen(k) -> tuple[int, str]:
    g = gate_state(k)
    if not g["closed"]:
        return 0, "Kernel Line 现在没有关闸。"
    was, g["closed"] = g["closed"], None
    gate_write(k, g)
    k.record.event("kernel_line_reopened", None, kernel=was.get("kernel"))
    banned = "、".join(fp[:12] for fp in g["banned"]) or "没有"
    return 0, f"Kernel Line 重新开了（之前因为 {was.get('kernel')} 关着）。永不再换的指纹：{banned}。"
