"""A paper Run: extract the PDF, run reviewed work and publish the note."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from kernel import calls, landing, launcher, paper_workflow, runs, sandbox_run, step
from kernel.paper_store import publish, write_json, write_text

def prepare(k, a: dict, cfg=None):
    ws = Path(a["workspace"])
    for name in ("impl", "review", "source"):
        (ws / name).mkdir(parents=True, exist_ok=True)
    paper = a["paper"]
    if paper["mode"] == "ask":
        for entry in paper["sources"]:
            dest = ws / "source" / entry["slug"]
            dest.mkdir()
            shutil.copy2(Path(paper["vault"]) / entry["note"], dest / "note.md")
            for name in ("pages.json", "fulltext.md"):
                shutil.copy2(Path(entry["source_dir"]) / name, dest / name)
            pdf = Path(entry["source_dir"]) / "paper.pdf"
            if pdf.is_file():
                shutil.copy2(pdf, dest / "paper.pdf")
            assets = Path(paper["vault"]) / "assets" / entry["slug"]
            if assets.is_dir():
                shutil.copytree(assets, ws / "source" / "assets" / entry["slug"], dirs_exist_ok=True)
        write_json(ws / "source" / "papers.json", paper["sources"])
    else:
        shutil.copy2(paper["pdf"], ws / "source" / "paper.pdf")
        write_json(ws / "source" / "metadata.json", {key: value for key, value in paper.items()
                                                     if key not in ("vault", "pdftotext", "pdf")})
    a["phase"] = "work"


def extract(k, a: dict, cfg) -> tuple[int, str]:
    """PDF 解析也经总控运行，沿用时长上限和叫停。"""
    ws = Path(a["workspace"])
    if a["paper"]["mode"] == "ask" or (ws / "source" / "pages.json").is_file():
        return 0, ""
    inst = calls.new_instance(k, a, launcher.ROLES[0])
    started = time.monotonic()
    left = lambda: float(cfg.limits.per_attempt_seconds) - a["active_seconds"] - (time.monotonic() - started)
    kind, output, code = sandbox_run.run(k, a, inst, launcher.Launch((a["paper"]["pdftotext"], "-layout", "-enc", "UTF-8",
                                               str(ws / "source" / "paper.pdf"), str(ws / "impl" / "fulltext.txt"))),
                                       None, min(120, max(1, left())), left, label="paper-extract")
    a["active_seconds"] += time.monotonic() - started
    if kind in ("stopped", "time_limit"):
        ending = runs.Paused.stopped if kind == "stopped" else runs.Paused.limit_reached
        k.runs.end_segment(a, ending("PDF 解析已暂停，现场保留。"))
        return 3, output
    target = ws / "impl" / "fulltext.txt"
    if code or kind != "finished" or not target.is_file():
        raise ValueError("PDF 解析失败，请安装 Poppler 的 pdftotext，或配置 paper.pdftotext；" + output[-400:])
    pages = target.read_text(encoding="utf-8").split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    if not any(p.strip() for p in pages):
        raise ValueError("PDF 没有可提取的文本；当前版本需要文本型 PDF")
    write_json(ws / "source" / "pages.json", pages)
    write_text(ws / "source" / "fulltext.md", "\n\n".join(f"## Page {i}\n\n{text}" for i, text in enumerate(pages, 1)))
    target.unlink()
    return 0, ""


def drive(k, a: dict, cfg, team) -> tuple[int, str]:
    try:
        k.clear_stop()
        k.catch_stop_signals()
        k.runs.enter_running(a)
        code, text = extract(k, a, cfg)
        if code:
            return code, text
        if not a.get("paper_verified"):
            ending = step.run_segment(k, a, cfg, team)
            ok = isinstance(ending, runs.Finished) and ending.status == "succeeded"
            k.runs.end_segment(a, ending, more=ok)
            k.clear_stop()
            if not ok:
                return (3 if isinstance(ending, runs.Paused) else 1), a["reason"]
        error = paper_workflow.done_gate(k, a)
        if error:
            raise ValueError(error)
        a["paper_verified"] = True
        k.runs.save(a)
        publish(k.home, a)
        a["phase"] = "done"
        k.runs.end_segment(a, runs.Finished.succeeded("已保存论文阅读成果：" + a["paper_published"]))
        return 0, a["reason"]
    except (OSError, ValueError) as e:
        a["phase"] = "done"
        k.runs.end_segment(a, runs.Finished.failed(str(e)))
        return 1, str(e)


def advance(k, a, cfg, team, turn):
    drive(k, a, cfg, team)
    return landing.Recorded()


LINE = landing.Line(kind="paper", prepare=prepare, advance=advance,
                    rejected=lambda k, a, why: why)
