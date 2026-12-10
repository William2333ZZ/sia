"""Kernel Line 的流程（受保护的内核，ADR-0023）：SIA 改自己的 Kernel 时走的那条路。

默认关着：内核配置里不写 `"kernel_line": {"enabled": true}`，就和以前完全一样（碰了 Kernel 文件的候选照旧被拒）。

打开之后，标着 `kernel-line` 的工作项走这条路，一次 Run 分四段（记在尝试状态的 phase 里）：

1. work：实现区是正在运行的那份 Kernel 的完整拷贝（不是 SIA 的运行版本）。实例照常干活、把关方照常审。
2. kernel_verify：冻结候选，记下整棵树的指纹；静态把关（kernel/kernel_line.py）。没过就拒绝。
3. kernel_waiting：摘要（kernel/kernel_summary.py）交到“等批准”（kernel/kernel_approval.py），
   配了 GitHub 发布就推 `kernel/<Run>` 分支、对 master 开 PR。Run 停下，不计时不花钱，让出工位。
   批准人按指纹批（`sia approve-kernel`）或否（`sia reject-kernel`）；这个文件里没有任何一处替批准人批。
4. 批准之后由派活进程接着做：指纹再核一遍、用当时正在运行的那份 Kernel 的名单再把一次关，然后才第一次
   运行候选的代码——走过去再走回来（新 Kernel 完整做一次演练）、现有的测试跑候选、候选新加的测试。
   全过才合并 PR、把候选存进 Kernel 存储并滚动换上；有一项没过就拒绝，什么都不换。之后归看护程序（guard/）管试用期。

**批准之前，候选的代码一行都不运行。** 原因是实测出来的：macOS 上沙箱里的进程不能再起沙箱，而 Kernel 做一次 Run、
以及大部分测试，都要起沙箱；所以候选没法在沙箱里演练。这些检查只能在沙箱外跑，也就只能等批准之后。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from kernel import filelock, kernel_approval, kernel_line, kernel_summary, kernels, launcher, publish
from kernel.limits import ConfigError
from kernel.records import attempt_text, brief

KIND = "kernel"
LABEL = "kernel-line"
STAGE_DROP = ("tests/results/",)  # 跑检查时留下的耗时记录：不是改动，冻结候选时不带（基线里有的照旧保留）
SUITE = ("bin", "test")
DAY_SECONDS = 86400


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
    # 只跑名字以这些前缀开头的现有测试（给测试和演练用）。写了它，“现有的检查跑新 Kernel”就不算数：
    # 摘要里会写明只跑了一部分，checks 档也不会放行。
    suite_names: tuple = ()


_MINIMUM = {"max_waiting": 1, "per_day": 1, "checks_timeout_seconds": 10}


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
        if not isinstance(v, str) or not publish._BRANCH_NAME.match(v) or ".." in v:
            return off, f"内核配置里的 kernel_line.{key} 写的是 {v!r}，不能当分支名用；现在 Kernel Line 没有开。"
    names = spec.get("suite_names", [])
    if not isinstance(names, list) or not all(isinstance(n, str) and n.startswith("tests.") for n in names):
        return off, "内核配置里的 kernel_line.suite_names 要写成一组以 tests. 开头的名字；现在 Kernel Line 没有开。"
    return Settings(**{**spec, "approver": mode, "suite_names": tuple(names)}), ""


def _settings(k) -> Settings:
    return settings(publish._raw(k))[0]


def state_dir(k) -> Path:
    return kernel_approval.state_dir(k.kernel_dir)


def _candidate(k, a: dict) -> Path:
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


def _gate_write(k, g: dict) -> None:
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
    _gate_write(k, g)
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
    _gate_write(k, g)
    k.record.event("kernel_line_closed", None, why=kind, kernel=kernel, fingerprint=(fingerprint or "")[:12])
    return _closed_text(g["closed"])


def kernels_meta() -> str:
    return kernel_approval.KERNEL_META


def _closed_text(closed: dict) -> str:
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
    _gate_write(k, g)
    k.record.event("kernel_line_reopened", None, kernel=was.get("kernel"))
    banned = "、".join(fp[:12] for fp in g["banned"]) or "没有"
    return 0, f"Kernel Line 重新开了（之前因为 {was.get('kernel')} 关着）。永不再换的指纹：{banned}。"


# ====================================================================== 开工：实现区换成 Kernel 的完整拷贝

def prepare(k, a: dict) -> None:
    """version_flow.prepare 的最后一步。不是 Kernel Line 的 Run（没开、或工作项没标 kernel-line）什么也不做。"""
    item = a.get("item") or {}
    if LABEL not in (item.get("labels") or ()):
        return
    cfg, _ = settings(publish._raw(k))
    if not cfg.enabled:
        return
    a.update(kind=KIND, kernel_line={"approver": cfg.approver})
    closed = gate_state(k)["closed"]
    if closed:
        a["kernel_refused"] = _closed_text(closed)
        return
    base = kernels.current(k)
    root = kernels.path_of(k, base)
    if root is None:
        a["kernel_refused"] = ("Kernel Line 要以 Kernel 存储里正在运行的那一份为起点，但现在运行的 Kernel 不在存储里。"
                               "请决定方先运行一次 `sia switch-kernel <版本> --repo <内核仓库>`")
        return
    waiting = [p for p in kernel_approval.pending(state_dir(k))]
    if len(waiting) >= cfg.max_waiting:
        a["kernel_refused"] = (f"已经有 {len(waiting)} 个 Kernel 改动在等批准（上限 {cfg.max_waiting} 个）："
                               + "、".join(p["run"] for p in waiting) + "。等批准人处理完再做这一项")
        return
    recent = [r for r in kernel_approval.records(state_dir(k))
              if r.get("kind") == "submitted" and time.time() - kernels_time(r) < DAY_SECONDS]
    if len(recent) >= cfg.per_day:
        a["kernel_refused"] = f"最近 24 小时已经交了 {len(recent)} 个 Kernel 改动去等批准（上限 {cfg.per_day} 个），明天再做这一项"
        return
    impl = Path(a["workspace"]) / "impl"
    shutil.rmtree(impl, ignore_errors=True)
    shutil.copytree(root, impl, symlinks=True, ignore=shutil.ignore_patterns(*kernel_line.ownership.NOISE))
    a.pop("kernel_visible", None)
    a["kernel_line"]["base"] = base
    k.record.event("kernel_line_started", a["id"], kernel=base)


def kernels_time(rec: dict) -> float:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(rec.get("time"))).timestamp()
    except ValueError:
        return 0.0


# ====================================================================== 一次 Kernel Line 的 Run

def drive(k, a: dict, cfg, adapter) -> tuple[int, str]:
    """version_flow.drive 在 kind == "kernel" 时转到这里。返回（退出码, 大白话报告）。"""
    from kernel import supervisor as sv
    if a.get("kernel_refused"):
        a["phase"] = "done"
        k._finish(a, "failed", a["kernel_refused"] + "。")
        return sv.EXIT_FAILED, attempt_text(a)
    if a.get("phase", "work") == "work":
        code, text = k._drive(a, cfg, adapter)
        if a["status"] != "succeeded":
            return code, text
        a["phase"] = "kernel_verify"
        k._save(a)
    if a["phase"] == "kernel_verify":
        outcome = _verify(k, a, cfg, sv)
        if outcome is not None:
            return outcome
    if a["phase"] == "kernel_waiting":
        return _settle(k, a, sv)
    return sv.EXIT_FAILED, attempt_text(a)


def _title(a: dict) -> str:
    """工作项的标题（别人写的）放进 PR 标题、提交说明之前：洗掉控制字符和标记，限长。"""
    return brief(kernel_line.clean(a.get("request") or "", False), 60)


def _reject(k, a: dict, sv, why: str) -> tuple[int, str]:
    # 原因里可能带着候选自己打出来的字（日志尾巴、测试名）：洗掉控制字符和标记，限长，再往记录和 PR 里放。
    why = brief(kernel_line.clean(why, False), 1500)
    a["phase"] = "done"
    line = a.get("kernel_line", {})
    kernel_approval.withdraw(state_dir(k), a["id"])
    _close_pr(k, a, why)
    _remove(_candidate(k, a).parent)
    k.record.event("kernel_candidate_rejected", a["id"], reason=brief(why, 500), kernel=line.get("base"))
    k._finish(a, "failed", f"{why.rstrip('。')}。所以没有换 Kernel，正在运行的仍是 {kernels.current(k)}。")
    return sv.EXIT_FAILED, attempt_text(a)


def _pause(k, a: dict, sv, status: str, reason: str) -> tuple[int, str]:
    k._finish(a, status, reason)
    return sv.EXIT_PAUSED, attempt_text(a) + "\n" + sv._next_steps(status)


def _read_only(tree: Path) -> None:
    """把一棵树改成只读（目录也是）：冻结的候选谁都不该再动，包括批准之后跑起来的候选代码。"""
    for here, dirs, names in os.walk(tree, followlinks=False):
        for name in names:
            p = os.path.join(here, name)
            if not os.path.islink(p):
                os.chmod(p, stat.S_IMODE(os.lstat(p).st_mode) & ~0o222)
    for here, dirs, _ in os.walk(tree, topdown=False, followlinks=False):
        os.chmod(here, stat.S_IMODE(os.lstat(here).st_mode) & ~0o222)


def _writable(tree: Path) -> None:
    for here, dirs, names in os.walk(tree, followlinks=False):
        os.chmod(here, stat.S_IMODE(os.lstat(here).st_mode) | 0o700)
        for name in names:
            p = os.path.join(here, name)
            if not os.path.islink(p):
                os.chmod(p, stat.S_IMODE(os.lstat(p).st_mode) | 0o200)


def _remove(tree: Path) -> None:
    if os.path.isdir(tree) and not os.path.islink(tree):
        _writable(tree)
    shutil.rmtree(tree, ignore_errors=True)


def _copy(src: Path, dest: Path) -> None:
    """照抄一棵树，抄出来的那份可写（源是只读的冻结候选时也一样）。"""
    shutil.copytree(src, dest, symlinks=True, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*kernel_line.ownership.NOISE))
    _writable(dest)


class Unstageable(Exception):
    """实现区里有没法冻结的东西（管道、套接字、设备）。"""


def _stage(k, a: dict, base: Path) -> Path:
    """把实现区冻结成候选，放进 Kernel 存储（实例之后再怎么动实现区都不影响它）。
    缓存（__pycache__、*.pyc，ownership.NOISE）不带：植入的字节码进不了候选。
    管道、套接字、设备不拷（读管道会一直卡住）：有就抛 Unstageable，这次 Run 拒掉。"""
    impl, dest = Path(a["workspace"]) / "impl", _candidate(k, a)
    special = sorted(rel for rel, what in kernel_line.files(impl).items() if what == kernel_line.SPECIAL)
    if special:
        raise Unstageable("、".join(kernel_line.show(rel) for rel in special[:5]))
    _remove(dest.parent)
    dest.parent.mkdir(parents=True)
    shutil.copytree(impl, dest, symlinks=True, ignore=shutil.ignore_patterns(*kernel_line.ownership.NOISE))
    for rel in kernel_line.files(dest):
        if rel.startswith(STAGE_DROP) and not rel.endswith("/") and not (base / rel).exists():
            (dest / rel).unlink()
    _read_only(dest)
    return dest


MAX_SUMMARY_CHARS = 60_000  # GitHub 的 PR 正文上限是 65536 字，留一点余量


def _verify(k, a: dict, cfg, sv) -> tuple[int, str] | None:
    """冻结、把关、交到“等批准”。不运行候选的任何代码。返回 None 表示已经进了 kernel_waiting，接着往下走。"""
    line, st = a["kernel_line"], _settings(k)
    base = kernels.path_of(k, line["base"])
    if base is None:
        return _reject(k, a, sv, f"这次 Run 开工时的那份 Kernel（{line['base']}）已经不在 Kernel 存储里")
    try:
        cand = _stage(k, a, base)
    except Unstageable as e:
        return _reject(k, a, sv, f"Kernel Line 的静态把关没过：实现区里有不是普通文件的东西（管道、套接字之类），不收：{e}")
    if kernel_approval.fingerprint(cand) == kernel_approval.fingerprint(base):
        _remove(cand.parent)
        a["phase"] = "done"
        k.record.event("no_candidate", a["id"], kernel=line["base"])
        k._finish(a, "succeeded", a["reason"])
        return sv.EXIT_OK, attempt_text(a) + f"\n实现区和正在运行的 Kernel 相比没有任何改动，所以没有候选；Kernel 仍是 {line['base']}。"
    problems = kernel_line.gate(base, cand)
    if problems:
        shown = "；".join(problems[:8]) + (f"；……还有 {len(problems) - 8} 条" if len(problems) > 8 else "")
        return _reject(k, a, sv, f"Kernel Line 的静态把关没过：{shown}")
    fp = kernel_approval.fingerprint(cand)
    line["fingerprint"] = fp
    was = gate_state(k)["banned"].get(fp)
    if was:
        return _reject(k, a, sv, f"这个候选和被看护程序退回过的 {was.get('kernel')} 一模一样（指纹 {fp[:12]}），"
                                 "被退回过的指纹不再换上")
    k.record.event("kernel_gate_passed", a["id"], fingerprint=fp[:12])
    evidence = {"gate": True, "guard": kernel_approval.guard_in_place(k.kernel_dir, base=line["base"])}
    claim = _read_note(Path(a["workspace"]), "review/change-note.md")
    summary = kernel_summary.write(base, cand, run=a["id"], evidence=evidence, claim=claim, home=str(k.home),
                                   later=AFTER_APPROVAL, partial=st.suite_names)
    if len(summary) > MAX_SUMMARY_CHARS:
        # 摘要要原样放进 PR 正文，GitHub 的上限是 65536 字。放不下就整个拒掉——不截、也不留到开 PR 时再失败。
        return _reject(k, a, sv, f"给批准人的摘要有 {len(summary)} 字，PR 正文放不下（上限 {MAX_SUMMARY_CHARS} 字）："
                                 "改动拆成几次做")
    kernel_approval.submit(state_dir(k), run=a["id"], fingerprint=fp, summary=summary, evidence=evidence)
    line.update(fingerprint=fp, evidence=evidence)
    a["phase"] = "kernel_waiting"
    k._save(a)
    k.record.event("kernel_candidate_submitted", a["id"], fingerprint=fp[:12], approver=st.approver, evidence=evidence)
    try:
        _open_pr(k, a, st, base, cand, summary)
    except ConfigError as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
        return _pause(k, a, sv, "stopped", f"候选已经交到等批准，但 GitHub 上的 PR 没开成：{e}。用 `sia resume` 再试一次。")
    return None


_read_note = filelock.read_note


LOG_TAIL_BYTES = 64_000


def _read(path: Path) -> str:
    """读 Kernel 自己开的文件（日志、等批准的记录）的末尾一段。日志的内容是检查命令打出来的，可能非常大。
    实例写的文件用 _read_note。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - LOG_TAIL_BYTES))
            return f.read(LOG_TAIL_BYTES).decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def _read_all(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


# ====================================================================== 批准之后、换上之前的检查（在沙箱外运行候选的代码）

AFTER_APPROVAL = ("old_tests", "new_tests", "canary", "roundtrip")


SANDBOX_EXEC = "/usr/bin/sandbox-exec"
PS = "/bin/ps"


def _check_env(scratch: Path) -> dict[str, str]:
    """批准之后的检查用的环境：从零写起，不带派活进程环境里的任何东西（凭据、令牌、代理都进不来）。
    主目录和临时目录是一次性的，检查完连同整个目录删掉。"""
    import sys
    home, tmp = scratch / "home", scratch / "tmp"
    home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    return {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(home),
            "TMPDIR": str(tmp), "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}


def _box_profile(k, box: Path) -> str:
    """外层沙箱（新加的测试在里面跑）。盒子是它自己的一次性目录，里面只有候选的一份拷贝：
    - 写：只许写盒子。旧 Kernel 和“现有的检查”用的那几份拷贝在别的目录，盒子写不到、也读不到；
    - 读：不许读用户的主目录、SIA 的主目录（Kernel 存储、凭据、别的 Run 的现场）、别处的临时目录；
    - 不许联网；不许找系统服务（launchd、钥匙串、剪贴板……一个都不放行）；不许发苹果事件、不许叫系统打开东西；
      信号只能发给同一个盒子里的进程。这几条和给实例用的沙箱是同一套（kernel/launcher.py），只是更紧。
    规则是“默认放行、逐条拒绝”，不是“默认拒绝”：Python 自己要读的系统位置太散，默认拒绝在这台系统上起不来。
    在盒子里起不了内层沙箱（macOS 不让嵌套），所以要起实例的检查不能在这里跑。

    没有拒的：fork、另起会话、执行程序。盒子里的检查命令可以放出不停换进程号的进程，清理追不上（_run）；
    那样的进程仍然受上面这些规则管着，但会一直活着、占处理器和内存。"""
    import pwd
    import sys
    q, real = launcher._q, lambda x: os.path.realpath(str(x))
    box_ = real(box)
    deny = sorted({*launcher.READ_DENY_ROOTS, real(pwd.getpwuid(os.getuid()).pw_dir), real(k.home)})
    python = sorted({real(x) for x in (sys.prefix, sys.base_prefix, sys.exec_prefix, Path(sys.executable).parent)})
    python = [x for x in python if any(x.startswith(d.rstrip("/") + "/") for d in deny)]  # 解释器装在被拒的根里才要放行
    meta = sorted({a for x in (box_, *python) for a in launcher._ancestors(Path(x))})
    return "\n".join([
        "(version 1)",
        "(allow default)",
        "(deny file-read* " + " ".join(f"(subpath {q(d)})" for d in deny) + ")",
        "(allow file-read-metadata " + " ".join(f"(literal {q(m)})" for m in meta) + ")",
        "(allow file-read* " + " ".join(f"(subpath {q(x)})" for x in (box_, *python)) + ")",
        "(deny file-write*)",
        f"(allow file-write* (subpath {q(box_)}))",
        '(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/dtracehelper")'
        ' (regex #"^/dev/fd/"))',
        "(deny appleevent-send)",
        "(deny lsopen)",
        "(deny mach-lookup)",
        "(deny signal)",
        "(allow signal (target same-sandbox))",
        "(deny network*)",
        "(deny system-socket)",
    ]) + "\n"


def _snapshot() -> list[tuple[int, int, str, int, str]]:
    """此刻的进程：（进程号, 父进程号, 开始时间, 进程组号, 命令行）。看不了就是空的。"""
    import subprocess
    try:
        out = subprocess.run([PS, "-axo", "pid=,ppid=,pgid=,lstart=,command="], capture_output=True, text=True,
                             timeout=20, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        cols = line.split(None, 8)  # 开始时间固定是五段：Thu Dec 10 10:00:00 2026
        if len(cols) >= 8 and cols[0].isdigit() and cols[1].isdigit() and cols[2].isdigit():
            rows.append((int(cols[0]), int(cols[1]), " ".join(cols[3:8]), int(cols[2]), cols[8] if len(cols) > 8 else ""))
    return rows


def _started(lstart: str) -> float:
    try:
        return time.mktime(time.strptime(lstart, "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return 0.0


def _adopt(known: dict[int, str], groups: set[int], rows: list, since: float) -> None:
    """从一张进程快照里认出“我们的”进程，记进 known（进程号 → 开始时间）。只认两种：
    - 父进程是我们的，而且父进程此刻还在、开始时间和记下的一样（进程号被别的进程用了就对不上，不认）；
    - 所在的进程组是我们的进程带头建的，而且它是在这条检查命令开始之后才启动的
      （父进程已经没了、被系统收养的，靠这个找回来）。
    命令行里写着什么不作数：用户自己的进程（比如 tail 一份日志）可能碰巧带着同一个路径。"""
    now = {pid: when for pid, _, when, _, _ in rows}
    alive = {pgid for _, _, _, pgid, _ in rows}
    for gone in [g for g in groups if g not in alive or (g in now and now[g] != known.get(g))]:
        # 丢掉一个组，两种情况：没有任何进程还带着这个组号了；或者带头的那个号此刻是另一个进程
        # （开始时间对不上：组号被不相干的进程拿去用了）。带头的先退出、组里还有孤儿的，组留着，靠组号认孤儿。
        groups.discard(gone)
    grew = True
    while grew:
        grew = False
        for pid, ppid, when, pgid, _ in rows:
            if pid in known or pid == os.getpid():
                continue
            by_parent = ppid in known and now.get(ppid) == known[ppid]
            by_group = pgid in groups and _started(when) >= since
            if by_parent or by_group:
                known[pid] = when  # 这个号此刻不在 known 里才走到这儿（上面 continue 了）：不会改掉已经记下的
                grew = True
    for pid, _, when, pgid, _ in rows:
        if known.get(pid) == when and pgid == pid and pid != os.getpgrp():
            groups.add(pid)  # 我们的进程自己带头建的组（另起会话、另起进程组）


MARK = "SIA_KCHECK"  # 检查命令环境里的一次性记号：子孙进程默认都带着它


def _tagged_rows(lines: list[str], token: str, argv_len: dict[int, int] | None = None) -> dict[int, str]:
    """`ps -E` 的输出里，环境带着这次记号的进程：{进程号: 开始时间}。记号必须是单独的一个词，
    而且出现在命令行参数之后（ps 把环境接在参数后面）：参数里碰巧写着它的不算。"""
    want, out = f"{MARK}={token}", {}
    for line in lines:
        cols = line.split()
        if len(cols) < 7 or not cols[0].isdigit():
            continue
        pid = int(cols[0])
        if want not in cols[6 + (argv_len or {}).get(pid, 0):]:
            continue  # 只出现在命令行参数里：不是环境
        out[pid] = " ".join(cols[1:6])
    return out


def _tagged(token: str) -> dict[int, str]:
    """此刻环境里带着这次记号的进程。两次 fork、另起会话、父进程已经退出的，父子和进程组都认不到，靠这个认。"""
    import subprocess
    env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin"}
    try:
        full = subprocess.run([PS, "-axEwwo", "pid=,lstart=,command="], capture_output=True, text=True,
                              timeout=20, env=env).stdout.splitlines()
        if not any(f"{MARK}={token}" in line for line in full):
            return {}
        bare = subprocess.run([PS, "-axwwo", "pid=,command="], capture_output=True, text=True,
                              timeout=20, env=env).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return {}
    argv_len = {}
    for line in bare:
        cols = line.split()
        if cols and cols[0].isdigit():
            argv_len[int(cols[0])] = len(cols) - 1
    return _tagged_rows(full, token, argv_len)


def _remember(known: dict[int, str], found: dict[int, str]) -> None:
    """把认出来的进程记进 known。一个进程号的开始时间只记一次，之后一直拿它核对：
    那个进程没了、号被别的进程占了，开始时间对不上，就不会被当成原来那个。"""
    for pid, when in found.items():
        known.setdefault(pid, when)


def _sweep(known: dict[int, str], skip: int | None = None) -> int:
    """结束记下的所有进程：进程号和开始时间都还对得上才动手。返回结束了几个。"""
    killed = 0
    for pid, _, when, _, _ in _snapshot():
        if known.get(pid) == when and pid != os.getpid() and pid != skip:
            try:
                os.kill(pid, signal.SIGKILL)
                killed += 1
            except (ProcessLookupError, PermissionError):
                pass
    return killed


def _libc():
    import ctypes
    import ctypes.util
    lib = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
    lib.proc_listallpids  # 没有这个函数（不是 macOS）就在这里出错，调用方退回用 ps
    return lib


def _all_pids(lib) -> list[int]:
    import ctypes
    n = lib.proc_listallpids(None, 0)
    buf = (ctypes.c_int * (max(n, 0) + 256))()
    n = lib.proc_listallpids(buf, ctypes.sizeof(buf))
    return [pid for pid in buf[:max(n, 0)] if pid > 0]


def _carries(lib, pid: int, buf, want: bytes) -> bool:
    """这个进程带不带记号 want（b"SIA_KCHECK=…"）。直接问系统（sysctl KERN_PROCARGS2），不起 ps：一次几十微秒。
    系统给的是一整块：参数个数、可执行文件路径、填充、各个参数、各个环境变量，都用 NUL 隔开。
    这里**不去分哪段是参数、哪段是环境**（空串参数和填充分不清，分错一项就会漏掉记号——第七轮审查）：
    整块里有一项正好等于记号就算。记号是每次随机的 32 位十六进制，只有这条检查命令的子孙知道，
    所以“参数里写着它”的也只会是它们自己。读不了（进程没了、不是我们的）算不带。

    **看不见的一类（实测，2026-12-10）：系统自带的程序。** 进程跑的是苹果签名的程序（/bin/sh、/bin/sleep，
    连它们的拷贝也是）时，系统不把环境给出来，这里和 `ps -E` 都看不到记号。带着记号的进程只要换成这样的
    程序（exec），记号这条路就认不到它了；它还在父子、进程组的认法里，两次 fork 之后就都认不到。"""
    import ctypes
    size = ctypes.c_size_t(len(buf))
    if lib.sysctl((ctypes.c_int * 3)(1, 49, pid), 3, buf, ctypes.byref(size), None, 0) != 0 or size.value < 4:
        return False
    return want in buf.raw[4:size.value].split(b"\0")


def _watch_marked(token: str, seconds: float) -> set[int] | None:
    """清理之后的“事后发现”：在 seconds 这段时间里不停地直接看进程表，带着这次记号的进程，
    看到一个记一个、当场结束一个。返回看到过的进程号；这台系统上做不了（不是 macOS）返回 None。
    每一轮都把所有进程重新读一遍，不记“看过、没记号”的：同一个进程号可能换了程序（exec 会换环境），
    也可能已经是另一个进程。
    比 ps 快得多（ps 看一遍几十毫秒，每几十毫秒就换一个进程号的，ps 根本看不见——实测）。
    仍然不是保证：把环境清空的看不见；每次都恰好躲在两次看之间的也看不见。"""
    import ctypes
    try:
        lib = _libc()
        buf = ctypes.create_string_buffer(1 << 20)
        want, me = f"{MARK}={token}".encode(), os.getpid()
        seen: set[int] = set()
        deadline = time.monotonic() + seconds
        while True:
            for pid in _all_pids(lib):
                if pid != me and _carries(lib, pid, buf, want):
                    seen.add(pid)
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
            if time.monotonic() >= deadline:
                return seen
            time.sleep(0.002)
    except (OSError, AttributeError, ValueError, TypeError):
        return None


LOOK_SECONDS = 1.0        # 多久看一次进程表。看得再勤也追不上不停 fork 的进程（实测），所以不靠勤
AFTER_WATCH_SECONDS = 1.0  # 清理之后再盯多久，找带着记号还活着的
AFTER_LOOKS = 3            # 直接看进程表做不了（不是 macOS）时退回用 ps：看几次
AFTER_LOOK_SECONDS = 0.3   # 每次隔多久


def _run(k, argv: list[str], cwd: Path, log: Path, timeout: float, time_left,
         env: dict[str, str]) -> tuple[str, int, int]:
    """跑一条检查命令，输出写进 log。返回（结局, 退出码, 清理之后还看到几个带记号的进程活着）；
    结局：finished / timeout / stopped / time_limit。叫停（`sia stop`）和每 Run 的时长上限照常管着它。

    结束时清理它放出来的进程。**这是尽力而为，不是保证**，认的办法有三种：
    - 父子：父进程是我们的、而且此刻还在（每秒看一次进程表）；
    - 进程组：我们的进程带头建的组里、这条命令开始之后启动的；
    - 记号：环境里带着这次的一次性记号（MARK）的。
    **清不掉的**：任何重新 fork 得比“看一次进程表再动手”更快的进程（睡几毫秒、fork、父退出、子另起会话，
    如此不停），不需要清空环境——我们记下的进程号，等到动手时已经不是它了。把环境清空的，连看都看不见。
    所以清理之后再盯一秒（_watch_marked，直接看进程表）：带着记号还活着的，看到就结束，并数出来交给调用方——
    看到过就算“没清干净”，那次检查算没过、候选不换上。
    这只是把“悄悄留下”变成“多半会被看见”：清空了环境的，仍然看不见、也清不掉。
    留下的进程被什么关着，见 _box_profile 和 ADR-0023 剩余风险 19。"""
    import secrets
    import subprocess
    known: dict[int, str] = {}
    groups: set[int] = set()
    since = time.time() - 2  # 开始时间只精确到秒
    token = secrets.token_hex(16)

    def tagged() -> dict[int, str]:
        return {pid: when for pid, when in _tagged(token).items() if _started(when) >= since}

    def look() -> None:
        rows = _snapshot()
        if proc.pid not in known:  # 只记一次：它结束以后，占着同一个号的别的进程不是它
            _remember(known, {pid: when for pid, _, when, _, _ in rows if pid == proc.pid})
            groups.add(proc.pid)  # start_new_session：它自己带头的组
        _remember(known, tagged())
        _adopt(known, groups, rows, since)

    with open(log, "w") as out:
        proc = subprocess.Popen(argv, cwd=str(cwd), env={**env, MARK: token}, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, start_new_session=True)
        deadline, kind, looked = time.monotonic() + timeout, "finished", 0.0
        left: set[int] = set()
        try:
            while proc.poll() is None:
                if time.monotonic() - looked >= LOOK_SECONDS:
                    look()
                    looked = time.monotonic()
                if k._stop_requested():
                    kind = "stopped"
                elif time_left() <= 0:
                    kind = "time_limit"
                elif time.monotonic() >= deadline:
                    kind = "timeout"
                if kind != "finished":
                    break
                time.sleep(0.1)
        finally:
            look()
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
            for _ in range(3):  # 进程组没了之后再看：刚被系统收养的、杀的时候刚生出来的，也认回来
                look()
                if not _sweep(known, skip=proc.pid):
                    break
            watched = _watch_marked(token, AFTER_WATCH_SECONDS)  # 事后发现：带着记号还活着的
            if watched is not None:
                left |= watched
            else:
                for _ in range(AFTER_LOOKS):  # 退回用 ps：几次看到的合在一起
                    time.sleep(AFTER_LOOK_SECONDS)
                    alive = tagged()
                    left |= set(alive)
                    _remember(known, alive)
                    _sweep(known, skip=proc.pid)  # 看到了就再试着结束一次；结束不掉也已经记下了
    return kind, proc.returncode, len(left)


def _rows(root: Path, name: str) -> list[dict] | None:
    """读检查命令写下的结果（bin/test --json）。写它的是候选的代码，所以当敌意数据读：不跟链接、只认普通文件、
    限大小（filelock.read_note），每一项的 id 和 status 都得是不长的字符串。有一处不对就整份不认。"""
    try:
        data = json.loads(_read_note(root, name))
    except (ValueError, RecursionError, MemoryError):  # 嵌套极深、极大的内容：按“读不了”算，不让进程死在这里
        return None
    ok = isinstance(data, list) and all(
        isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("status"), str)
        and 0 < len(r["id"]) <= 300 and len(r["status"]) <= 40 for r in data)
    return [r for r in data if not r.get("fixture")] if ok else None


def _against_baseline(base_rows: list[dict] | None, rows: list[dict]) -> str:
    """候选那一遍和基准（旧测试跑旧 Kernel）比：跑的项要一样，跳过的项要一样。一样返回空串，否则是原因。
    基准里某一项过没过不看：候选那一遍另有“必须全部通过”管着。"""
    if not base_rows:
        return "基准没跑出来（现有的检查跑旧 Kernel 没有留下结果），没法比跑了哪些、跳过了哪些"

    def some(ids) -> str:
        ids = sorted(ids)
        return "、".join(ids[:5]) + (f" 等 {len(ids)} 项" if len(ids) > 5 else "")
    old, new = {r["id"] for r in base_rows}, {r["id"] for r in rows}
    old_skip = {r["id"] for r in base_rows if r["status"] == "skip"}
    new_skip = {r["id"] for r in rows if r["status"] == "skip"}
    if old - new:
        return f"旧 Kernel 上跑的这些项，候选上没有跑：{some(old - new)}"
    if new - old:
        return f"候选上多跑出了旧 Kernel 上没有的项：{some(new - old)}（现有的检查一个字没改，不该多出来）"
    if new_skip - old_skip:
        return f"这些项在旧 Kernel 上是跑了的，在候选上被跳过了：{some(new_skip - old_skip)}"
    if old_skip - new_skip:
        return f"这些项在旧 Kernel 上是跳过的，在候选上却跑了：{some(old_skip - new_skip)}（和基准不一样，请人看）"
    return ""


BOXED = ("new_tests",)                  # 在外层沙箱里跑的
UNBOXED = ("roundtrip", "old_tests")    # 要起实例（内层沙箱），所以只能在沙箱外跑；环境是从零写的，主目录是一次性的


def _checks(k, a: dict, base: Path, cand: Path, st: Settings, time_left) -> tuple[str, str, dict]:
    """返回（结局, 没过的原因, {"evidence":…, "counts":…}）。结局：finished / stopped / time_limit。

    两个一次性目录，每次都新建、名字带随机串、绝不复用（上一次留下的进程就算还活着，也碰不到这一次的）：
    - out：旧 Kernel、候选、去掉新测试的候选，在沙箱外跑的两项检查用；
    - box：只有候选的一份拷贝，新加的测试在外层沙箱里用，沙箱只许写这一个目录。
    用完不管过没过都删掉。"""
    work = Path(a["workspace"]).parent
    for stale in [*work.glob(f"{a['id']}-kcheck*"), *work.glob(f"{a['id']}-kbox*")]:
        _remove(stale)  # 上一次没收尾留下的
    out = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kcheck-", dir=work))
    box = Path(tempfile.mkdtemp(prefix=f"{a['id']}-kbox-", dir=work))
    try:
        left_behind: list[str] = []
        return _left_verdict(_checks_in(k, a, base, cand, st, time_left, out, box, left_behind), left_behind)
    finally:
        _remove(out)
        _remove(box)


def _left_verdict(result: tuple[str, str, dict], left_behind: list[str]) -> tuple[str, str, dict]:
    """检查命令清理之后还有带记号的进程活着：不管别的结果怎样（过了、没过、被叫停、到了时长上限），
    这次都按没过算，候选不换上，要重新提交。这句话放在原因的最前面。"""
    if not left_behind:
        return result
    return "finished", ("有进程没清干净：检查命令放出来的进程，清理之后还活着（" + "、".join(left_behind)
                        + "）。这个候选不换上，要重新提交；留下的进程请人查一下（`ps -axEww | grep SIA_KCHECK`）。"
                        + (f"另外：{result[1]}" if result[1] else "")), {}


def _checks_in(k, a: dict, base: Path, cand: Path, st: Settings, time_left, ws: Path, box: Path,
               left_behind: list[str]) -> tuple[str, str, dict]:
    import sys
    old_files, new_files = kernel_line.files(base), kernel_line.files(cand)
    added_tests = sorted(r for r in new_files if r not in old_files and r.startswith("tests/") and r.endswith(".py"))
    for name, src in (("old", base), ("new", cand), ("mix", cand)):
        _copy(src, ws / name)
    for rel in added_tests:  # 现有的测试跑候选时，候选新加的测试不在场（它们另跑）
        (ws / "mix" / rel).unlink()
    _copy(cand, box / "new")
    env, box_env = _check_env(ws), _check_env(box)
    logs = Path(a.get("log_dir") or k.runs_dir / a["id"])
    logs.mkdir(parents=True, exist_ok=True)
    k.record.event("kernel_checks_started", a["id"], added_tests=added_tests, suite_names=list(st.suite_names),
                   boxed=list(BOXED), unboxed=list(UNBOXED))

    def run(label: str, cwd: str, *argv: str, boxed: bool = False) -> tuple[str, str, int]:
        log = logs / f"{len(list(logs.glob('*.out'))) + 1:03d}-{label}.out"
        command = [sys.executable, *argv]
        if boxed:
            command = [SANDBOX_EXEC, "-p", _box_profile(k, box), *command]
        kind, code, left = _run(k, command, (box if boxed else ws) / cwd, log, float(st.checks_timeout_seconds),
                                time_left, box_env if boxed else env)
        if left:
            left_behind.append(f"{label}（{left} 个，{'在外层沙箱里' if boxed else '在沙箱外，没有任何东西关着它'}）")
            k.record.event("kernel_check_left_processes", a["id"], check=label, count=left, boxed=boxed)
        return kind, " ".join(_read(log).splitlines()[-6:]), code

    def ended(kind: str, what: str) -> tuple[str, str, dict] | None:
        if kind in ("stopped", "time_limit"):
            return kind, "", {}
        if kind == "timeout":
            return "finished", f"{what}跑了 {st.checks_timeout_seconds} 秒还没跑完，按没过处理", {}
        return None

    # 一、走过去再走回来：旧 Kernel、候选、再回旧 Kernel，各完整做一次 Run（假智能体、假 GitHub）。用旧 Kernel 的代码来查。
    kind, tail, code = run("kernel-roundtrip", "old", "-m", "kernel.roundtrip_check", "--old", str(ws / "old"),
                           "--new", str(ws / "new"))
    stop = ended(kind, "走过去再走回来")
    if stop:
        return stop
    if code != 0:
        return "finished", "走过去再走回来没过：" + brief(tail, 800), {}

    # 二、现有的测试跑候选：必须全部通过（并行时没过的组，bin/test 自己会单独再跑一遍）。
    if not (ws / "mix" / SUITE[0] / SUITE[1]).is_file():
        return "finished", "这份 Kernel 没有 bin/test，没法做“现有的检查跑新 Kernel”", {}
    kind, tail, code = run("kernel-suite", "mix", "bin/test", "--json", str(ws / "mix.json"), *st.suite_names)
    stop = ended(kind, "现有的检查跑候选")
    if stop:
        return stop
    rows = _rows(ws, "mix.json")
    bad = sorted(r["id"] for r in rows or [] if r["status"] not in ("ok", "skip"))
    if code != 0 or not rows or bad:
        why = ("没通过的有 " + "、".join(bad[:5]) + (f" 等 {len(bad)} 项" if len(bad) > 5 else "")) if bad \
            else "检查没有正常跑完：" + brief(tail, 400)
        return "finished", f"现有的检查跑候选没过：{why}", {}
    # 基准：同样的测试在同样的环境里跑旧 Kernel。候选那一遍跑的项、跳过的项必须和它一样——
    # “跳过”也算通过，所以不比的话，让一条检查在候选上跳过就等于关掉了它（ADR-0023 第 4 条之三）。
    kind, tail, _ = run("kernel-suite-baseline", "old", "bin/test", "--json", str(ws / "old.json"), *st.suite_names)
    stop = ended(kind, "现有的检查跑旧 Kernel（基准）")
    if stop:
        return stop
    differs = _against_baseline(_rows(ws, "old.json"), rows)
    if differs:
        return "finished", f"现有的检查跑候选没过：{differs}", {}
    old_tests = True if not st.suite_names else f"只跑了一部分（{'、'.join(st.suite_names)}，{len(rows)} 项）"

    # 三、候选新加的测试：在外层沙箱里跑。这些文件没有经过形状检查，是候选里最不受约束的代码。
    added_count = 0
    if added_tests:
        if not os.access(SANDBOX_EXEC, os.X_OK):
            return "finished", f"这台机器上没有 {SANDBOX_EXEC}，起不了外层沙箱；新加的检查不在沙箱外跑", {}
        mods = [r[:-3].replace("/", ".") for r in added_tests]
        kind, tail, code = run("kernel-new-tests", "new", "bin/test", "--json", str(box / "added.json"), *mods, boxed=True)
        stop = ended(kind, "新加的检查")
        if stop:
            return stop
        # 这份结果是盒子里的进程写的：只当数据看，名字不合规矩的一律不认。
        mine = [r for r in (_rows(box, "added.json") or [])
                if isinstance(r["id"], str) and r["id"].startswith(tuple(m + "." for m in mods))
                and kernel_line._PLAIN_PATH.fullmatch(r["id"]) and len(r["id"]) <= 200]
        added_count = len(mine)
        bad = sorted(r["id"] for r in mine if r["status"] != "ok")
        if code != 0 or bad or not mine:
            why = ("没通过的有 " + "、".join(bad[:5])) if bad else ("一项都没跑出来" if not mine else "检查命令没有正常结束")
            return "finished", (f"候选新加的检查没过：{why}（新加的检查在外层沙箱里跑：只能写一次性目录、不能联网、"
                                "不能起实例；需要这些的检查过不了）"), {}
    k.record.event("kernel_checks_passed", a["id"], ran=len(rows), added=added_count)
    return "finished", "", {"evidence": {"old_tests": old_tests, "new_tests": True, "canary": True, "roundtrip": True},
                            "counts": {"old_tests": len(rows), "new_tests": added_count}}


# ====================================================================== 等批准、换上

def holding(k, a: dict) -> bool:
    """这个停着的 Run 是不是 Kernel Line 上还不能接着做的（派活循环问）：还没有批准或否决，
    或者批了但看护程序不在位。checks 档下检查全过的不算等。"""
    if a.get("kind") != KIND or a.get("phase") != "kernel_waiting" or a.get("status") != "waiting":
        return False
    line, st = a.get("kernel_line", {}), _settings(k)
    if gate_state(k)["closed"]:
        return True  # 关着闸：批没批都不往下走，等人开
    last = kernel_approval.verdict_for(state_dir(k), a["id"], line.get("fingerprint", ""))
    if last is None:
        return not (st.approver == "checks" and kernel_approval.auto_verdict(_evidence(k, line))[0])
    if last["verdict"] != "approve":
        return False
    return st.require_guard and not kernel_approval.guard_in_place(k.kernel_dir, base=line.get("base"))


def _evidence(k, line: dict) -> dict:
    return {**(line.get("evidence") or {}), "guard": kernel_approval.guard_in_place(k.kernel_dir, base=line.get("base"))}


def _settle(k, a: dict, sv) -> tuple[int, str]:
    line, st = a["kernel_line"], _settings(k)
    d, fp = state_dir(k), line["fingerprint"]
    gate = gate_state(k)
    if line.get("installed") and kernels.current(k) == line["installed"]:
        return _installed(k, a, sv)  # 上次换到最后一步进程没了：已经换上，补上收尾
    if line.get("installed") and not _was_current(k, line["installed"]):
        # 记下了要换成哪一份，还没改 current.json 进程就没了：它从来没被换上过。忘掉这一笔，照常往下走。
        k.record.event("kernel_switch_unfinished", a["id"], kernel=line["installed"])
        for key in ("installed", "replaced", "approved"):
            line.pop(key, None)
        k._save(a)
    if line.get("installed"):
        # 换上过，之后又不是它了（看护程序退回的，或者人换走的）：这次 Run 到此为止，绝不把它再换上。
        kernel_approval.withdraw(d, a["id"])
        _remove(_candidate(k, a).parent)
        a["phase"] = "done"
        k.record.event("kernel_not_reinstalled", a["id"], kernel=line["installed"], current=kernels.current(k))
        k._finish(a, "failed", f"这次改动换上过（{line['installed']}），之后被退回或换走了，现在运行的是 "
                               f"{kernels.current(k)}。不会再自动换上它。")
        return sv.EXIT_FAILED, attempt_text(a)
    if fp in gate["banned"]:
        return _reject(k, a, sv, f"这个候选的指纹（{fp[:12]}）被看护程序退回过，被退回过的指纹不再换上")
    if gate["closed"]:
        return _pause(k, a, sv, "waiting", _closed_text(gate["closed"]) + "。这个候选先放着，开闸之后再看")
    cand = _candidate(k, a)
    if not cand.is_dir() or kernel_approval.fingerprint(cand) != fp:
        return _reject(k, a, sv, "存着的候选和交去等批准时的指纹对不上（被动过或丢了），批准作废")
    verdict = kernel_approval.decide(d, a["id"], fp, st.approver, _evidence(k, line))
    if verdict.waiting:
        return _pause(k, a, sv, "waiting", f"候选 Kernel 已经冻结（指纹 {fp[:12]}），{verdict.note}。"
                      f"看摘要：`sia kernel-pending`；批：`sia approve-kernel {a['id']} {fp[:12]}`；"
                      f"否：`sia reject-kernel {a['id']} {fp[:12]} \"原因\"`")
    if not verdict.approved:
        return _reject(k, a, sv, f"批准人没有批准这个 Kernel 改动（{verdict.note}）")
    guard_gap = kernel_approval.guard_problem(k.kernel_dir, line["base"]) if st.require_guard else ""
    if guard_gap:
        return _pause(k, a, sv, "waiting", f"候选 Kernel 已经批准（{verdict.note}），但看护程序不在位（{guard_gap}），所以先不换上："
                      f"看护程序装好、在跑（`python3 -m guard install --home {k.home}`，再加载定时任务），"
                      "并且把现在运行的这一份记成“好的”之后，会自己接着做")
    base = kernels.path_of(k, line["base"])
    if kernels.current(k) != line["base"] or base is None:
        return _reject(k, a, sv, f"等批准的这段时间 Kernel 换过了（{line['base']} → {kernels.current(k)}），"
                                 "候选是照旧的那一份改的，不能直接换上；请重新做这一项")
    problems = kernel_line.gate(base, cand)  # 运行候选的代码之前再把一次关
    if problems:
        return _reject(k, a, sv, "批准之后再把一次关没过：" + "；".join(problems[:5]))
    # 批准了，才第一次运行候选的代码（在沙箱外）：三项检查全过才往下走。
    k._clear_stop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, k._on_signal)
    a.update(status="running", reason="", supervisor_pid=os.getpid())
    k._save(a)
    cfg = k._config()[0]
    start, spent = time.monotonic(), a["active_seconds"]

    def time_left() -> float:
        return float(cfg.limits.per_attempt_seconds) - (spent + time.monotonic() - start)

    if line.get("checked") != fp:  # 这棵树已经查过（例如合并没成、续做）就不再查一遍
        kind, failure, found = ("time_limit", "", {}) if time_left() <= 0 else _checks(k, a, base, cand, st, time_left)
        a["active_seconds"] = spent + time.monotonic() - start
        k._clear_stop()
        if kind == "stopped":
            return _pause(k, a, sv, "stopped", sv.STOPPED_REASON)
        if kind == "time_limit":
            return _pause(k, a, sv, "limit_reached", k._time_reason(cfg.limits))
        if failure:
            return _reject(k, a, sv, f"批准之后、换上之前的检查没过：{failure}")
        line.update(evidence={**line.get("evidence", {}), **found["evidence"]}, counts=found["counts"], checked=fp)
        k._save(a)
        kernel_approval.note_checks(d, a["id"], fp, line["evidence"], found["counts"])
    with filelock.hold(kernels.store(k).parent / "kernels.lock"):
        current = kernels.current(k)
        if current != line["base"]:
            return _reject(k, a, sv, f"等批准的这段时间 Kernel 换过了（{line['base']} → {current}），"
                                     "候选是照旧的那一份改的，不能直接换上；请重新做这一项")
        base = kernels.path_of(k, current)
        if gate_state(k)["closed"]:
            return _pause(k, a, sv, "waiting", _closed_text(gate_state(k)["closed"]) + "。这个候选先放着，开闸之后再看")
        # 检查跑完了（候选的代码在沙箱外运行过）：冻结的那份再算一遍指纹，必须还是批准的那个。
        if kernel_approval.fingerprint(cand) != fp:
            return _reject(k, a, sv, "跑完检查之后，冻结的候选和批准的指纹对不上了（被动过），不换")
        problems = kernel_line.gate(base, cand)  # 再把一次关：用此刻正在运行的那份的名单
        if problems:
            return _reject(k, a, sv, "换上之前再把一次关没过：" + "；".join(problems[:5]))
        if kernels.format_of(base) != kernels.format_of(cand):
            return _reject(k, a, sv, "候选改了状态格式，Kernel Line 不换这样的 Kernel")
        # 先把它抄进 Kernel 存储（只是存着，还没换上）：抄完、改名之前再算一遍指纹；已经有同名的一份也要对得上。
        # 之后合并和换上读的都是存储里核对过的这一份，不再读候选目录。
        kid = f"kl-{a['id']}-{fp[:8]}"
        state = kernels.state(k)
        fresh = kernels.path_of(k, kid) is None

        def matches(tree: Path) -> str:
            got = kernel_approval.fingerprint(tree)
            return "" if got == fp else f"存进 Kernel 存储的 {kid} 和批准的指纹对不上（批准的是 {fp[:12]}，这一份是 {got[:12]}）"

        try:
            kernels._install_tree(k, kid, lambda tmp: _copy(cand, tmp),
                                  {"ref": f"{st.branch_prefix}{a['id']}", "fingerprint": fp, "from": current,
                                   "repo": state.get("repo"), "approved_by": verdict.by}, verify=matches)
        except kernels.SwitchRefused as e:
            return _reject(k, a, sv, f"{e}，不换")
        stored = kernels.path_of(k, kid)
        try:
            _merge_pr(k, a, st, base, stored, verdict.note)
        except ConfigError as e:
            k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))
            return _pause(k, a, sv, "stopped", f"候选已经批准，但 GitHub 上的 PR 没合并成：{e}。没有换 Kernel；用 `sia resume` 再试一次。")
        if matches(stored):  # 换上之前最后看一眼。走到这里合并已经做了：明说，并且关闸等人。
            problem = matches(stored)
            if fresh:
                shutil.rmtree(stored, ignore_errors=True)
            if line.get("merged"):
                return _reject(k, a, sv, problem + "。" + close_line(k, MERGED_NOT_SWITCHED, kernel=kid, fingerprint=fp))
            return _reject(k, a, sv, problem + "，不换")
        line.update(installed=kid, replaced=current, approved=verdict.note)
        k._save(a)  # 先记下要换成哪一份：下面换到一半进程没了，续做时认得出已经换上
        state.update(previous=current, current=kid, pending=None, switched_at=time.time())
        kernels._save_state(k, state)
    k.record.event("kernel_switched", a["id"], kernel=kid, previous=current, mode="kernel_line",
                   fingerprint=fp[:12], approved_by=verdict.by)
    return _installed(k, a, sv)


def _was_current(k, kid: str) -> bool:
    """kid 有没有真的当过“当前那份”（之后被退回或换走）。看三处：current.json 里的上一份、看护程序留的标记、事件记录。"""
    state = kernels.state(k)
    guard = state.get("guard") if isinstance(state.get("guard"), dict) else {}
    if kid in (state.get("current"), state.get("previous"), guard.get("rolled_back_from")):
        return True
    try:
        with open(k.kernel_dir / "records" / "events.jsonl", encoding="utf-8") as f:
            for row in f:
                if kid in row and ('"kernel_switched"' in row or '"guard_rolled_back"' in row):
                    return True
    except OSError:
        pass
    return False


def _installed(k, a: dict, sv) -> tuple[int, str]:
    line = a["kernel_line"]
    kernel_approval.withdraw(state_dir(k), a["id"])
    _remove(_candidate(k, a).parent)
    a["phase"] = "done"
    k._finish(a, "succeeded", f"Kernel 改动已经批准并换上（{line['approved']}）：{line['replaced']} → {line['installed']}。"
              "新开工的 Run 用新 Kernel，派活进程下一轮自己换过去；之后是试用期，出问题由看护程序换回上一份好的。"
              "手动回去：`sia switch-kernel --back`。")
    return sv.EXIT_OK, attempt_text(a)


# ====================================================================== GitHub：kernel/<Run> 分支、对 master 的 PR

def _publishing(k, st: Settings) -> bool:
    return st.publish and publish.settings(publish._raw(k)) is not None


def _changed(base: Path, cand: Path) -> list[str]:
    old, new = kernel_line.files(base), kernel_line.files(cand)
    # 把关不许删文件，所以只有改的和新加的。Kernel 存储自己写的那张标签不是仓库里的文件。
    return sorted(r for r in new if old.get(r) != new[r] and r != kernel_approval.KERNEL_META)


def _push_branch(k, a: dict, st: Settings, base: Path, cand: Path, gh) -> str:
    """在 base_branch 的头上加一个提交（只带这次改的文件），推到 kernel/<Run>。返回提交号；
    base_branch 上这些文件已经全是候选的内容时（上次合并成了、没来得及记下）什么都不推，返回空串。

    base_branch 上这些文件必须和正在运行的 Kernel 里的一样（新加的文件必须还不存在），否则不推：
    那说明 master 和正在运行的 Kernel 已经不是一回事，合进去会盖掉别人的改动。"""
    repo = state_dir(k) / "git"
    publish._init_repo(repo)
    url, auth = gh.git_remote()

    def git(*args: str, **kw) -> str:
        return publish._git(repo, *auth, *args, **kw)

    if not git("ls-remote", url, f"refs/heads/{st.base_branch}").strip():
        raise ConfigError(f"GitHub 上没有 {st.base_branch} 分支")
    git("fetch", "-q", "--no-tags", url, f"+refs/heads/{st.base_branch}:refs/remotes/origin/{st.base_branch}")
    head = git("rev-parse", f"refs/remotes/origin/{st.base_branch}").strip()
    listed = {}
    for entry in git("ls-tree", "-r", "-z", head).split("\0"):
        if entry:
            meta, rel = entry.split("\t", 1)
            listed[rel] = meta.split()[2]
    changed = _changed(base, cand)
    # --no-filters：按文件的原样算，不经 .gitattributes 里的换行、过滤器（那些会让算出来的和文件里的不是一回事）。
    blobs = {rel: git("hash-object", "--no-filters", "-w", "--", str(cand / rel)).strip() for rel in changed}
    if changed and all(listed.get(rel) == blobs[rel] for rel in changed):
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        git("read-tree", head, index=index)
        for rel in changed:
            was = git("hash-object", "--no-filters", "--", str(base / rel)).strip() if (base / rel).is_file() else None
            if listed.get(rel) not in (was, blobs[rel]):
                raise ConfigError(f"{st.base_branch} 上的 {rel} 和正在运行的 Kernel 里的不一样"
                                  f"（{st.base_branch} 和正在运行的 Kernel 不是同一份），所以不往上合")
            blob = blobs[rel]
            mode = "100755" if os.access(cand / rel, os.X_OK) else "100644"
            git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{rel}", index=index)
        tree = git("write-tree", index=index).strip()
    message = (f"Kernel Line：{_title(a)}（{a['id']}）\n\n改动的文件：" + "、".join(changed)
               + f"\n候选指纹：{a['kernel_line']['fingerprint']}\n")
    sha = git("commit-tree", tree, "-p", head, stdin=message).strip()
    git("push", "-q", "--force", url, f"{sha}:refs/heads/{st.branch_prefix}{a['id']}")
    return sha


def _open_pr(k, a: dict, st: Settings, base: Path, cand: Path, summary: str) -> None:
    if not _publishing(k, st):
        return
    from kernel import desks
    gh = desks.sia(k).gh
    line = a["kernel_line"]
    head = _push_branch(k, a, st, base, cand, gh)
    if not head:
        return  # base_branch 上已经是候选的内容：没有可开的 PR
    line["head"] = head
    branch = f"{st.branch_prefix}{a['id']}"
    number = gh.find_pr(branch)
    title = f"Kernel Line：{_title(a)}（{a['id']}）"
    if number is None or (gh.get_pr(number) or {}).get("state") != "open":
        number = gh.open_pr(title, summary, branch, st.base_branch)
    else:
        gh.edit_pr(number, title, summary)
    line["pr"] = number
    k._save(a)
    k.record.event("kernel_pr_opened", a["id"], pr=number, branch=branch)


def _pending_summary(k, a: dict) -> str:
    try:
        return json.loads(_read_all(state_dir(k) / "pending" / f"{a['id']}.json"))["summary"]
    except (ValueError, KeyError, TypeError):
        return "见批准记录"


def _merge_pr(k, a: dict, st: Settings, base: Path, cand: Path, note: str) -> None:
    if not _publishing(k, st):
        return
    from kernel import desks
    gh = desks.sia(k).gh
    line = a["kernel_line"]
    if line.get("merged"):
        return
    if not line.get("pr"):
        _open_pr(k, a, st, base, cand, _pending_summary(k, a))
    if not line.get("pr"):
        line["merged"] = True  # 连 PR 都不用开：base_branch 上已经是候选的内容
        k._save(a)
        return
    head = _push_branch(k, a, st, base, cand, gh)  # master 这期间可能动过：重新对着它的头做一次
    if not head:
        # 上一次合并已经成了，只是没来得及记下进程就没了：master 上的内容就是候选，算合并过，接着换上。
        line["merged"] = True
        k._save(a)
        k.record.event("kernel_pr_merged", a["id"], pr=line.get("pr"), already=True)
        return
    line["head"] = head
    gh.merge_pr(line["pr"], line["head"], f"Kernel Line：{_title(a)}（{a['id']}）",
                f"批准：{note}\n候选指纹：{line['fingerprint']}")
    line["merged"] = True
    k._save(a)
    k.record.event("kernel_pr_merged", a["id"], pr=line["pr"])


def _close_pr(k, a: dict, why: str) -> None:
    line = a.get("kernel_line", {})
    if not line.get("pr") or line.get("merged"):
        return
    try:
        from kernel import desks
        desks.sia(k).gh.close_pr(line["pr"], f"没有换上：{why}")
    except (ConfigError, KeyError) as e:
        k.record.event("kernel_pr_failed", a["id"], error=brief(str(e), 300))


# ====================================================================== 派活循环每轮看一眼

def catch_up(k, dm) -> None:
    """撤掉没人等的候选（它的 Run 被放弃了）；把看护程序新写的告警转给决定方。出错不挡派活。"""
    try:
        d = state_dir(k)
        runs = {a["id"]: a for a in k._attempts() if a.get("kind") == KIND}
        for p in kernel_approval.pending(d):
            a = runs.get(p["run"])
            if a is None or a["status"] in ("abandoned", "failed", "succeeded"):
                kernel_approval.withdraw(d, p["run"])
                if a is not None:
                    _close_pr(k, a, "这次 Run 已经结束或被放弃")
                    _remove(_candidate(k, a).parent)
                k.record.event("kernel_candidate_withdrawn", p["run"])
        g = gate_state(k)
        if g["closed"] and not g["reported"]:
            dm.report(_closed_text(g["closed"]) + "。")
            g["reported"] = True
            _gate_write(k, g)
            k.record.event("kernel_line_close_reported", None, kernel=g["closed"].get("kernel"),
                           fingerprint=(g["closed"].get("fingerprint") or "")[:12])
        alert, seen_file = k.kernel_dir / "guard" / "ALERT.md", d / "alerts-seen"
        if alert.is_file():
            text = alert.read_text(encoding="utf-8", errors="replace")
            try:
                seen = int(seen_file.read_text())
            except (OSError, ValueError):
                seen = 0
            if len(text) > seen:
                dm.report("看护程序的告警（Kernel 试用期）：\n\n" + text[seen:].strip())
                d.mkdir(parents=True, exist_ok=True)
                filelock.replace_text(seen_file, str(len(text)))
                k.record.event("guard_alert_reported", None)
    except (OSError, ValueError, ConfigError) as e:
        k.record.event("kernel_line_catch_up_failed", None, error=brief(str(e), 300))


# ====================================================================== 批准人的命令

def command(k, cmd: str, run: str | None, fingerprint: str | None, note: str) -> tuple[int, str]:
    """`sia kernel-pending`、`sia approve-kernel <Run> <指纹> [说明]`、`sia reject-kernel <Run> <指纹> <原因>`。"""
    d = state_dir(k)
    if cmd == REOPEN:
        return reopen(k)
    if cmd == "kernel-pending":
        waiting = kernel_approval.pending(d)
        closed = gate_state(k)["closed"]
        head = [_closed_text(closed) + "。", ""] if closed else []
        if not waiting:
            return 0, "\n".join(head + ["没有等批准的 Kernel 改动。"])
        parts = head + [f"有 {len(waiting)} 个 Kernel 改动在等批准："]
        for p in waiting:
            parts += ["", "=" * 60, p["summary"].rstrip()]
        return 0, "\n".join(parts)
    a = next((x for x in k._attempts() if x["id"] == run), None)
    if a is None or a.get("kind") != KIND or a.get("phase") != "kernel_waiting" or a["status"] != "waiting":
        return 2, f"没有记下：{run} 不是一个正在等批准的 Kernel 改动（`sia kernel-pending` 查看）。"
    if cmd == "reject-kernel" and not note.strip():
        return 2, "没有记下：否掉要写原因。"
    # 记批准只有一个入口：kernel_approval 自己的命令。这里只是转过去（有测试把守：Kernel 里别处不许直接记）。
    import contextlib
    import io
    verb = "approve" if cmd == "approve-kernel" else "reject"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = kernel_approval.main([verb, run, fingerprint or "", "--home", str(k.home), "--note", note])
    if code != 0:
        return code, out.getvalue().strip()
    k.record.event("kernel_verdict_given", run, verdict=verb, fingerprint=(fingerprint or "")[:12])
    tail = ("它会自己接着做（再把一次关、合并、换上）" if verb == "approve" else "它会自己收尾")
    return 0, (out.getvalue().strip() + f"\n`sia serve` 正在运行的话{tail}；没在运行就用 `sia resume {a['number']}`。")
