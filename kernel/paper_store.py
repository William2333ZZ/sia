"""Paper batches, source catalog and Markdown publication; no agent runtime."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from kernel import paper_sources as sources

def read_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def write_json(path: Path, value):
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def store(home: Path) -> Path:
    return Path(home) / "kernel" / "papers"


def config(home: Path) -> dict:
    value = read_json(Path(home) / "kernel" / "config.json", {}).get("paper", {})
    if not value.get("vault"):
        raise ValueError('请在 kernel/config.json 的 paper.vault 中填写 Obsidian 知识库目录')
    return value


def batch_file(home: Path, name: str) -> Path:
    if not re.fullmatch(r"b-\d{8}-\d{12}", name):
        raise ValueError("批次编号格式不对；使用 sia paper status 查看编号")
    return store(home) / "batches" / (name + ".json")


def new_batch(home: Path, mode: str, title: str, items: list[dict], reread=False) -> dict:
    batch = {"id": datetime.now().astimezone().strftime("b-%Y%m%d-%H%M%S%f"),
             "mode": mode, "title": title, "items": items, "reread": reread}
    write_json(batch_file(home, batch["id"]), batch)
    return batch


def catalog(home: Path) -> dict:
    return read_json(store(home) / "catalog.json", {})


def slug(paper: dict) -> str:
    return hashlib.sha256((paper["id"] + paper.get("version", "") + paper.get("sha256", "")).encode()).hexdigest()[:16]


def duplicate(home: Path, paper: dict) -> dict | None:
    for old in catalog(home).values():
        if (old.get("sha256") == paper.get("sha256") or
                (old["id"] == paper["id"] and old.get("version", "") == paper.get("version", ""))):
            if (Path(config(home)["vault"]).expanduser() / old["note"]).is_file():
                return old
    return None


def select_notes(home: Path, question: str, limit: int) -> list[dict]:
    vault = Path(config(home)["vault"]).expanduser()
    words = re.findall(r"[a-zA-Z0-9_-]+|[\u4e00-\u9fff]{2,}", question.lower())
    scored = []
    for index, item in enumerate(catalog(home).values()):
        note = vault / item["note"]
        if note.is_file():
            text = note.read_text(encoding="utf-8").lower()
            score = sum(text.count(word) for word in words)
            scored.append((score, index, item))
    scored.sort(key=lambda row: row[:2], reverse=True)
    return [row[2] for row in scored[:limit]]


def batch_summary(home: Path, batch: dict) -> str:
    lines = [f"批次 {batch['id']}：{batch['title']}"]
    for item in batch["items"]:
        paper = item.get("paper", {})
        lines.append(f"- [{item.get('state', 'pending')}] {paper.get('title') or item.get('input', '')}"
                     + (f" → {item['note']}" if item.get("note") else "")
                     + (f"；{item['error']}" if item.get("error") else ""))
    return "\n".join(lines)


def obsidian_math(text: str) -> str:
    sections = re.split(r"(```.*?```|`[^`\n]*`)", text, flags=re.S)
    for i in range(0, len(sections), 2):
        sections[i] = sections[i].replace(r"\[", "$$").replace(r"\]", "$$").replace(r"\(", "$").replace(r"\)", "$")
    return "".join(sections)


def publish(home: Path, a: dict):
    paper = a["paper"]
    ws = Path(a["workspace"])
    root = ws / "impl"
    vault = Path(paper["vault"])
    name = paper["slug"]
    folder = "topics" if paper["mode"] == "ask" else "papers"
    rel = f"{folder}/{name}.md"
    settings = config(home)
    if paper.get("metadata_corrected") and paper.get("zotero_key") and settings.get("zotero"):
        sources.Zotero(settings["zotero"]).update_metadata(paper)
    assets = root / "assets"
    if assets.is_dir():
        shutil.copytree(assets, vault / "assets" / name, dirs_exist_ok=True)
    note = obsidian_math((root / "note.md").read_text(encoding="utf-8"))
    note = re.sub(r"(!\[[^\]]*\]\()assets/", r"\g<1>../assets/" + name + "/", note)
    metadata = {"title": paper["title"], "year": paper.get("year", ""),
                "doi": paper.get("doi", ""), "arxiv": paper.get("arxiv", ""),
                "version": paper.get("version", ""), "zotero_key": paper.get("zotero_key", ""), "tags": ["paper-reading"]}
    header = "---\n" + "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in metadata.items()) + "\n---\n\n"
    write_text(vault / rel, header + note)
    a["paper_published"] = rel
    if paper["mode"] != "ask":
        entries = catalog(home)
        entries[name] = {key: paper.get(key, "") for key in
                         ("id", "slug", "title", "authors", "year", "doi", "arxiv", "version", "sha256", "url", "zotero_key")}
        entries[name].update(note=rel, batch=paper["batch"], source_dir=str(ws / "source"))
        write_json(store(home) / "catalog.json", entries)


def update_index(home: Path, batch: dict):
    vault = Path(config(home)["vault"]).expanduser()
    entries = catalog(home)
    summary = [f"# {batch['title']}", ""]
    for item in batch["items"]:
        title = item.get("paper", {}).get("title") or item.get("input", "")
        if item.get("state") == "published":
            summary.append(f"- [{title}](../{item['note']})")
        else:
            summary.append(f"- {title}：{item.get('state', 'pending')} {item.get('error', '')}")
    write_text(vault / "topics" / (batch["id"] + ".md"), "\n".join(summary) + "\n")
    lines = ["# 论文阅读索引", ""]
    for paper in entries.values():
        lines.append(f"- [{paper['title']}]({paper['note']}) · {paper.get('year', '')} {paper.get('version', '')}")
    lines += ["", "## 主题分析", ""]
    for path in sorted((vault / "topics").glob("*.md")):
        lines.append(f"- [{path.stem}](topics/{path.name})")
    write_text(vault / "index.md", "\n".join(lines) + "\n")
