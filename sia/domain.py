"""领域：领域是一份"我叫什么、这类工作要交付什么、我有哪些 Line"的说明。

领域与编排方案之间只留一道很薄的边界，不做插件框架：
- brief(request)：这类工作要交付什么（默认领域"改进 SIA 自身"，编排方案直接用它）；
- Domain.lines()：这个领域有哪些 Line，键 -> 定义文件路径（None 表示写在代码里的默认 Line）；
  角色文件按 definition.py 的惯例放在定义文件旁（<名>.roles.json），不另列。
默认领域在代码里；其余领域是 sia/domains/*.json 里的纯数据（name、brief 模板含 {request}、lines 键 -> 定义文件名，
定义文件在 sia/definitions/ 下），加一个领域不用改引擎代码。
"""

from __future__ import annotations

import json
from pathlib import Path

NAME = "改进 SIA 自身"
DEFAULT_LINE = "default"
DOMAINS_DIR = Path(__file__).parent / "domains"
DEFINITIONS_DIR = Path(__file__).parent / "definitions"


class DomainError(Exception):
    """领域或 Line 取不到，信息是大白话。"""


def brief(request: str) -> str:
    return (f"这是一项「{NAME}」的工作。改进需求：{request}\n"
            "要做到：在实现区里对 SIA 自己的代码做出改动，并附上能证明改动有效的测试。")


class Domain:
    def __init__(self, name: str, brief_fn, lines: dict):
        self.name, self._brief, self._lines = name, brief_fn, lines

    def brief(self, request: str) -> str:
        return self._brief(request)

    def lines(self) -> dict:
        return dict(self._lines)


def _from_data(path: Path) -> Domain:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        name, tpl, raw = obj["name"], obj["brief"], obj["lines"]
        if not (isinstance(name, str) and isinstance(tpl, str) and isinstance(raw, dict)
                and all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items())):
            raise ValueError("name、brief 要是文字，lines 要是 键 -> 文件名")
        return Domain(name, lambda request: tpl.replace("{request}", request),
                      {k: DEFINITIONS_DIR / v for k, v in raw.items()})
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise DomainError(f"领域文件 {path.name} 读不了或不合格：{e}") from e


def all_domains() -> dict:
    """{领域名: Domain}：默认领域在前，再加 sia/domains/*.json。"""
    found = {NAME: Domain(NAME, brief, {DEFAULT_LINE: None})}
    for p in sorted(DOMAINS_DIR.glob("*.json")):
        d = _from_data(p)
        if d.name in found:
            raise DomainError(f"领域名“{d.name}”重复了（{p.name}）")
        found[d.name] = d
    return found


def get(name: str) -> Domain:
    domains = all_domains()
    if name not in domains:
        raise DomainError(f"没有叫“{name}”的领域。现有的领域：{'、'.join(domains)}。")
    return domains[name]


def line_path(domain_name: str, key: str):
    """“领域名 + Line 键”取定义文件路径；None 表示默认 Line。取不到抛 DomainError。"""
    lines = get(domain_name).lines()
    if key not in lines:
        raise DomainError(f"领域“{domain_name}”里没有叫“{key}”的 Line。它有的 Line：{'、'.join(lines)}。")
    path = lines[key]
    if path is not None and not path.exists():
        raise DomainError(f"领域“{domain_name}”的 Line“{key}”指向的定义文件不存在：{path.name}")
    return path
