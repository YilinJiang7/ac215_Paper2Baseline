"""List the functions and modules that the tests do not run, from coverage XML reports.

Usage (from the repository root, after `pytest --cov=... --cov-report=xml` in each component):
    python3 scripts/untested_report.py backend/coverage.xml runner/coverage.xml ...

Each report is the Cobertura XML that pytest-cov writes. For every source file the
script finds the uncovered lines and maps them to the enclosing function or method
with Python's ast module. It prints Markdown with three groups per component:
  - modules no test runs at all (0% line coverage),
  - functions no test enters (every executable line uncovered),
  - partly tested functions (some lines uncovered), with the line numbers.
Only the standard library is used, so any Python 3.11+ can run it.
"""
from __future__ import annotations

import argparse
import ast
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def functions(tree: ast.AST) -> list[tuple[str, int, int]]:
    """(qualified name, first line, last line) of every function, innermost last."""
    found: list[tuple[str, int, int]] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{child.name}"
                # The body only: the `def` line itself runs when the module is imported.
                found.append((name, child.body[0].lineno, child.end_lineno or child.lineno))
                visit(child, f"{name}.")
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    return found


def owner(line: int, spans: list[tuple[str, int, int]]) -> str:
    """The innermost function containing a line, or <module> for top-level code."""
    best = "<module>"
    for name, start, end in spans:
        if start <= line <= end:
            best = name  # later entries are nested deeper
    return best


def ranges(lines: list[int]) -> str:
    out, start, prev = [], None, None
    for n in sorted(lines):
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(f"{start}" if start == prev else f"{start}-{prev}")
            start = prev = n
    if start is not None:
        out.append(f"{start}" if start == prev else f"{start}-{prev}")
    return ", ".join(out)


def analyse(report: Path) -> tuple[str, float, list[str], list[str], list[str]]:
    root = ET.parse(report).getroot()
    sources = [Path(s.text) for s in root.iter("source") if s.text]
    component = report.resolve().parent.name
    rate = float(root.get("line-rate", 0)) * 100
    untested_modules, untested_functions, partial = [], [], []
    for cls in sorted(root.iter("class"), key=lambda c: c.get("filename", "")):
        filename = cls.get("filename", "")
        hits = {int(ln.get("number")): int(ln.get("hits")) for ln in cls.iter("line")}
        if not hits:
            continue
        missed = [n for n, h in hits.items() if h == 0]
        path = next((s / filename for s in sources if (s / filename).is_file()), Path(filename))
        label = (path.relative_to(report.resolve().parent) if path.is_absolute()
                 and path.is_relative_to(report.resolve().parent) else Path(filename)).as_posix()
        if not missed:
            continue
        if len(missed) == len(hits):
            untested_modules.append(f"`{label}` ({len(hits)} lines)")
            continue
        try:
            spans = functions(ast.parse(path.read_text(encoding="utf-8")))
        except (OSError, SyntaxError):
            spans = []
        by_function: dict[str, list[int]] = {}
        executable: dict[str, int] = {}
        for n in hits:
            executable[owner(n, spans)] = executable.get(owner(n, spans), 0) + 1
        for n in missed:
            by_function.setdefault(owner(n, spans), []).append(n)
        for name, lines in sorted(by_function.items(), key=lambda kv: min(kv[1])):
            if name != "<module>" and len(lines) == executable.get(name):
                untested_functions.append(f"`{label}` `{name}()` (lines {ranges(lines)})")
            else:
                shown = "module level" if name == "<module>" else f"`{name}()`"
                partial.append(f"`{label}` {shown}: lines {ranges(lines)}")
    return component, rate, untested_modules, untested_functions, partial


def render(results) -> str:
    out = []
    for component, rate, modules, funcs, partial in results:
        out.append(f"### {component} ({rate:.0f}% line coverage)\n")
        if not (modules or funcs or partial):
            out.append("Every line is run by at least one test.\n")
            continue
        for title, items in (("Modules no test runs", modules),
                             ("Functions no test enters", funcs),
                             ("Partly tested functions (uncovered lines)", partial)):
            if items:
                out.append(f"**{title}**\n")
                out.extend(f"- {item}" for item in items)
                out.append("")
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("reports", nargs="+", type=Path, help="coverage.xml files")
    args = parser.parse_args()
    results = [analyse(r) for r in args.reports if r.is_file()]
    sys.stdout.write(render(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
