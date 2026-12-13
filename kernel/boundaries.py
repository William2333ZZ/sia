"""Source scan for the boundaries (protected Kernel, ADR-0013; Order #26).

It only parses the source and never runs it. Two places share it:
- tests/test_boundaries.py checks the Kernel and SIA's own part in the repo with it;
- before a swap, the Kernel checks the candidate with it (kernel/candidate_checks.py).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from kernel import ownership


def sources(root: Path, skip: tuple[Path, ...] = ()) -> list[Path]:
    return sorted(p for p in Path(root).rglob("*.py")
                  if not any(s == p or s in p.parents for s in skip) and "__pycache__" not in p.parts)


def parse(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def imported(tree: ast.AST):
    """Every absolute import in a file: (top-level package, line number). Relative imports inside a package do not
    count."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0], node.lineno
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module.split(".")[0], node.lineno


def where(path: Path, line: int, base: Path) -> str:
    return f"{path.relative_to(base)}:{line}"


def imports_of(root: Path, banned: set[str], base: Path, skip: tuple[Path, ...] = ()) -> list[str]:
    return [f"{where(p, line, base)} imports {name}"
            for p in sources(root, skip) for name, line in imported(parse(p)) if name in banned]


def non_stdlib_imports(root: Path, own: set[str], base: Path, skip: tuple[Path, ...] = ()) -> list[str]:
    allowed = set(sys.stdlib_module_names) | own
    return [f"{where(p, line, base)} imports {name}"
            for p in sources(root, skip) for name, line in imported(parse(p)) if name not in allowed]


def modifiable_problems(tree: Path) -> list[str]:
    """The boundary rules SIA's own part breaks, in plain words. tree is a version's file tree (or the repo root). It
    scans every .py there that the Kernel does not own (ADR-0014: everything off the list is SIA's own part), not just
    sia/."""
    tree = Path(tree)
    kernel = tuple(tree / d.rstrip("/") for d in ownership.KERNEL_DIRS)
    # SIA's own part's top-level modules and packages (sia, maybe tools later) may import each other: not third-party.
    own = {p.stem if p.suffix == ".py" else p.name for p in tree.iterdir()
           if p not in kernel and (p.suffix == ".py" or (p.is_dir() and any(p.rglob("*.py"))))}
    out = []
    try:
        out += [f"{f}: SIA's own part must not import Kernel modules. It asks the Kernel through the orchestration protocol's JSON"
                for f in imports_of(tree, {"kernel"}, tree, skip=kernel)]
        out += [f"{f}: SIA's own part uses only the Python standard library. It asks the decision maker before it needs a third-party package"
                for f in non_stdlib_imports(tree, own | {"kernel"}, tree, skip=kernel)]
    except (SyntaxError, UnicodeDecodeError, ValueError) as e:
        out.append(f"Some source cannot be parsed ({e.__class__.__name__}: {e})")
    return out
