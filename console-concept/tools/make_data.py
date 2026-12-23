#!/usr/bin/env python3
"""Writes the two data files the concept service serves.

data/live.json    the real part: one export of a real SIA home (sia-console/design/live-example.json),
                  cut at a busy moment. Timestamps stay as exported; the service moves them forward
                  when it starts, so that the cut becomes "now".
data/sample.json  the made-up part: the items waiting on the owner, the Order to approve, the Leader
                  chat, and one Run that waits on a Seat. The real export has no example of those.
"""
import json
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC = ROOT / "sia-console" / "design" / "live-example.json"
OUT = HERE.parent / "data"

DAY = "2026-12-10"
T = datetime.fromisoformat(f"{DAY}T11:47:30+08:00")
P = datetime.fromisoformat


def iso(dt):
    return dt.isoformat(timespec="seconds")


def at(hms):
    return f"{DAY}T{hms}+08:00"


def seat_at(seat):
    """A Seat as it was at the cut: segments that start later are dropped, one that runs on stays open."""
    out = {k: v for k, v in seat.items() if k not in ("segments", "state", "current")}
    segs = []
    for g in seat["segments"]:
        s, e = P(g["start"]), P(g["end"])
        if e <= s or s > T:
            continue
        g = dict(g)
        if e > T:
            g["end"], g["live"] = None, True
        segs.append(g)
    out["segments"] = segs
    live = [g for g in segs if g["live"]]
    if live:
        g = live[-1]
        out["state"] = "busy"
        out["current"] = {"item": g["item"], "title": g["title"], "station": g["station"],
                          "model": out["models"].get("implementer"), "last_line": ""}
    else:
        last = max((P(g["end"]) for g in segs), default=None)
        out["state"] = "idle"
        out["current"] = None
        out["last_end"] = iso(last) if last else None
    return out


def run_at(run):
    """A Run as it was at the cut: one that ends later is still running, with the stations it has reached."""
    if P(run["started"]) > T:
        return None
    r = dict(run)
    ended = P(r["ended"]) if r["ended"] else None
    if ended is None or ended > T:
        r["state"], r["ended"], r["result"], r["link"] = "running", None, None, None
        stations = []
        for s in r["stations"]:
            if P(s["start"]) > T:
                continue
            s = dict(s)
            if s["end"] and P(s["end"]) > T:
                s["end"] = None
            stations.append(s)
        r["stations"] = stations
    return r


def main():
    d = json.loads(SRC.read_text())
    seats = [seat_at(s) for s in d["seats"]]
    runs = [r for r in (run_at(r) for r in d["runs"]) if r]

    before = lambda items, key: [x for x in items if P(x[key]) <= T]
    releases = before(d["releases"], "at")
    decisions = before(d["decisions"], "at")
    feed = before(d["feed"], "at")
    window_start = P(d["window"]["start"])

    live = {
        "source": "sia-console/design/live-example.json",
        "cut": iso(T),
        "window": {"start": iso(window_start), "end": iso(T), "minutes": round((T - window_start).total_seconds() / 60)},
        "agencies": d["agencies"],
        "version": {"current": max(r["version"] for r in releases), "today": len(releases)},
        "run_stats": {"total": d["run_stats"]["total"] - sum(1 for r in d["runs"] if P(r["started"]) > T),
                      "active": sum(1 for r in runs if r["state"] == "running")},
        "capacity": d["capacity"],
        "paused": d["paused"],
        "seats": seats,
        "runs": runs,
        "releases": releases,
        "decisions": decisions,
        "feed": feed,
        "pipelines": d["pipelines"],
    }

    # ---- sample: a Run that waits for the owner, on a Seat that is idle at the cut ----
    title = "#545 后续：审查材料里附上被拒命令的完整输出"
    seat5 = next(s for s in seats if s["id"] == 5)
    sample = {
        "home": {"dir": "~/sia-home", "goalRepo": "William2333ZZ/sia-goal",
                 "places": ["William2333ZZ/sia", "William2333ZZ/sia-console"]},
        "run": {"id": "a-0296", "item": 569, "ref": None, "title": title, "agency": "sia", "seat": 5,
                "state": "waiting", "started": at("11:44:10"), "ended": None,
                "stations": [{"station": "implement", "start": at("11:44:10"), "end": at("11:46:40")},
                             {"station": "wait", "start": at("11:46:40"), "end": None}],
                "result": None, "link": None, "sample": True},
        "seat": {
            "id": 5,
            "segments": [
                {"run": "a-0296", "item": 569, "title": title, "agency": "sia", "category": "line", "line": "default",
                 "station": "implement", "start": at("11:44:10"), "end": at("11:46:40"), "live": False},
                {"run": "a-0296", "item": 569, "title": title, "agency": "sia", "category": "line", "line": "default",
                 "station": "wait", "start": at("11:46:40"), "end": None, "live": True},
            ],
            "current": {"item": 569, "title": title, "station": "wait",
                        "model": seat5["models"].get("implementer"), "last_line": ""},
        },
        "inbox": {
            "items": [
                {"n": 12, "kind": "question", "run": "a-0296", "order": "#569", "about": "Order #569",
                 "at": at("11:46:40"),
                 "text": "被拒命令的输出现在只留前 200 个字符。审查材料里要带完整输出（上限 8000 字符），还是保留截断版、另外给出日志位置？\n\n两种做法都能让把关方看到原文。带完整输出更直接，但长输出会占掉把关方的上下文。",
                 "triage": "分诊 agent 的建议：带完整输出，上限 8000 字符；实测被拒输出极少超过 4000 字符。"},
                {"n": 13, "kind": "approval", "run": "a-0296", "order": "#569", "about": "对已锁定任务单的改动",
                 "at": at("11:47:05"),
                 "text": "把任务单第 2 条里的“只留前 200 个字符”改成“最多 8000 字符”。任务单已锁定，改动要你批准。",
                 "triage": ""},
            ],
            "unapproved": [{"number": 570, "title": "把被拒命令的完整输出写进运行详情页", "failed": False,
                            "at": at("11:40:00")}],
        },
        "chat": {"messages": [
            {"id": "m-1", "role": "owner", "at": at("11:06:12"),
             "text": "工厂页的时间线太密了，四个座位做同一单时，看不出是一件事。能不能改一下？"},
            {"id": "m-2", "role": "leader", "at": at("11:07:02"),
             "proposals": [{"id": "p-1", "kind": "order", "repo": "William2333ZZ/sia", "labels": [],
                            "title": "给工厂页的时间线加图例，并按单归并色块",
                            "body": "做什么：时间线加图例；同一张单的色块在各个工位上连成一条。\n\n做完的标准：不悬停也能看出哪种颜色是哪个工位、哪几段是同一张单。",
                            "status": "filed", "url": "https://github.com/William2333ZZ/sia/issues/42", "number": 42}],
             "text": "我看了时间线：色块按工位排，同一张单的色块散在几行里，页面上也没有图例说明颜色。\n\n我起草了一张单：加图例，并把同一张单的色块归到一起。你确认后才会提交。"},
            {"id": "m-3", "role": "owner", "at": at("11:21:40"),
             "text": "提吧。另外记一下：运行列表需要能按失败筛选。"},
            {"id": "m-4", "role": "leader", "at": at("11:22:05"),
             "proposals": [
                 {"id": "p-2", "kind": "note", "repo": "William2333ZZ/sia-goal", "labels": ["from-owner"],
                  "title": "运行列表需要能按失败筛选",
                  "body": "还没有拆成单，留给下一轮规划。", "status": "open"},
             ],
             "text": "已提为 William2333ZZ/sia#42。筛选那条我先记成给 leader 的备忘，还没有拆成单。"},
        ]},
    }

    OUT.mkdir(exist_ok=True)
    (OUT / "live.json").write_text(json.dumps(live, ensure_ascii=False, indent=1) + "\n")
    (OUT / "sample.json").write_text(json.dumps(sample, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({
        "live": str(OUT / "live.json"), "sample": str(OUT / "sample.json"),
        "cut": live["cut"], "window_minutes": live["window"]["minutes"],
        "busy_seats": [s["id"] for s in seats if s["state"] == "busy"],
        "runs": len(runs), "running": live["run_stats"]["active"], "releases": len(releases),
        "decisions": len(decisions), "feed": len(feed), "version": live["version"],
    }, ensure_ascii=False, indent=2))


main()
