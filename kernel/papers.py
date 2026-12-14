"""Paper batch coordinator: collect sources and run each paper sequentially."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from urllib.error import URLError

from kernel import paper_sources as sources
from kernel import runs, workflow_host
from kernel.limits import ConfigError
from kernel.supervisor import Kernel
from kernel.paper_line import drive, prepare
from kernel.paper_store import (batch_file, batch_summary, catalog, config, duplicate, new_batch,
                                publish, read_json, select_notes, slug, store, update_index,
                                write_json, write_text)
from kernel.paper_workflow import next_step, validate_artifact

def run_batch(home: Path, batch: dict, download_only=False, resume=False) -> tuple[int, str]:
    settings = config(home)
    k = cfg = adapter = None
    if not download_only:
        if sys.platform not in ("darwin", "linux"):
            return 2, (f"批次 {batch['id']} 已保存。智能体执行需要 macOS 或 Linux；"
                       "Windows 用户请在 WSL 中运行。")
        try:
            k = Kernel(home)
            cfg, adapter = k.config.startable(k)
            k.lock()
            if resume:
                k.runs.recover()
            else:
                k.preflight(cfg)
        except (ConfigError, runs.Refused) as e:
            return 2, f"批次 {batch['id']} 已保存：{e}"
    zotero = sources.Zotero(settings["zotero"]) if settings.get("zotero") else None
    save = lambda: write_json(batch_file(home, batch["id"]), batch)
    try:
        for index, item in enumerate(batch["items"]):
            if item.get("state") in ("published", "duplicate"):
                continue
            if k and k.stop_requested():
                return 3, batch_summary(home, batch) + "\n已叫停，使用 paper resume 续做。"
            item.pop("error", None)
            try:
                if batch["mode"] != "ask":
                    directory = store(home) / "sources" / batch["id"] / str(index + 1)
                    paper = item.get("paper", {})
                    if not paper.get("pdf") or not Path(paper["pdf"]).is_file():
                        downloaded = zotero.download(paper["zotero_key"], directory) if zotero and paper.get("zotero_key") else None
                        if downloaded:
                            paper.update(downloaded)
                            paper["id"] = sources.identity(paper)
                            paper.setdefault("version", "")
                        else:
                            paper = sources.resolve(item["input"], directory, paper)
                        item["paper"] = paper
                        item["state"] = "downloaded"
                        save()
                    if zotero:
                        zotero.ingest(paper, batch.get("collection") or settings.get("collection", "SIA Papers"), save)
                        item["state"] = "ingested"
                        save()
                    old = duplicate(home, paper) if not batch["reread"] else None
                    if old:
                        item.update(state="duplicate", note=old["note"])
                        save()
                        continue
                    paper["slug"] = slug(paper)
                else:
                    paper = item["paper"]
                if download_only:
                    continue
                if item.get("attempt"):
                    a = k.runs.get(item["attempt"])
                    if runs.is_succeeded(a) and a.get("paper_published"):
                        item.update(state="published", note=a["paper_published"])
                        save()
                        continue
                    if runs.is_pending(a):
                        if runs.is_waiting(a):
                            if workflow_host.decision_maker(k).open_items(a["id"]):
                                return 3, batch_summary(home, batch) + "\n请先用 sia inbox 回答问题。"
                        k.runs.resumed(a)
                    elif not runs.is_succeeded(a) and not a.get("paper_verified"):
                        a = None
                else:
                    a = None
                if a is None:
                    task = {**paper, "mode": batch["mode"], "batch": batch["id"],
                            "vault": str(Path(settings["vault"]).expanduser().resolve()),
                            "pdftotext": settings.get("pdftotext") or shutil.which("pdftotext") or "pdftotext"}
                    a = k.runs.create(paper["title"])
                    a.update(kind="paper", paper=task)
                    prepare(k, a, cfg)
                    k.runs.save(a)
                    item["attempt"] = a["id"]
                item["state"] = "reading"
                save()
                code, report = drive(k, a, cfg, adapter)
                item["state"] = "published" if code == 0 else a["status"]
                if a.get("paper_published"):
                    item["note"] = a["paper_published"]
                    for field in ("title", "authors", "title_source"):
                        if field in a["paper"]:
                            item["paper"][field] = a["paper"][field]
                if code:
                    item["error"] = a["reason"]
                save()
                if code == 3:
                    return code, batch_summary(home, batch) + "\n使用 sia paper resume " + batch["id"] + " 续做。"
            except (OSError, ValueError, URLError) as e:
                item.update(state="failed", error=str(e))
                save()
        code = 1 if any(i.get("state") == "failed" for i in batch["items"]) else 0
        if not download_only:
            update_index(home, batch)
        return code, batch_summary(home, batch)
    finally:
        if k and hasattr(k, "lock_file"):
            k.lock_file.close()
