"""A tool's failure reaches the model as a failure, worded so it knows what to do next.

``ModelRetry(str(exc))`` tells the model what broke and nothing about what to do next, so a
small model retries the same call. A failure returned as a value (a rendered diagnostic, an
``ok``/``error`` dict, a ``merged: False``) reads as a success on the operator's card. A
tool raises ``ModelRetry`` or ``ToolFailed`` (``tools/failures.py``) instead.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
_RAISES = {"ModelRetry", "ToolFailed"}
_FAILURE_KEYS = {"ok", "error"}

#: Modules still returning failures as values. Must be empty once the migration is done.
UNMIGRATED = frozenset[str]()

#: Returns failure text for the toolset wrapper to raise, not a tool's result.
_NOT_TOOLS = frozenset({"tools/recover.py"})


def _modules() -> list[Path]:
    return [
        *sorted((BACKEND / "tools").glob("*.py")),
        *sorted((BACKEND / "plugins").glob("*/tools.py")),
        BACKEND / "services" / "plugins" / "calls.py",
    ]


def _name(path: Path) -> str:
    return path.relative_to(BACKEND).as_posix()


def _bare(arg: ast.expr) -> bool:
    """``str(x)``, ``f"{x}"`` or a bare variable: the exception's text and nothing else. An
    upper-case name is a worded constant."""
    if isinstance(arg, ast.Name):
        return not arg.id.isupper()
    if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "str":
        return True
    return isinstance(arg, ast.JoinedStr) and all(
        isinstance(value, ast.FormattedValue) for value in arg.values
    )


def _worded_in_place(value: ast.expr) -> bool:
    """An ``error`` value the tool wrote itself, not a field of the record it returns."""
    return not isinstance(value, ast.Attribute)


def _failure_as_value(node: ast.Return) -> bool:
    value = node.value
    if isinstance(value, ast.Call):
        return isinstance(value.func, ast.Name) and value.func.id == "render_tool_error"
    if not isinstance(value, ast.Dict):
        return False
    for key, item in zip(value.keys, value.values, strict=True):
        if not isinstance(key, ast.Constant):
            continue
        if key.value == "ok" or (key.value == "error" and _worded_in_place(item)):
            return True
        if isinstance(item, ast.Constant) and isinstance(item.value, bool):
            return True
    return False


def _bare_raises() -> list[str]:
    found: list[str] = []
    for path in _modules():
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in _RAISES
                and node.args
                and _bare(node.args[0])
            ):
                found.append(f"{_name(path)}:{node.lineno}")
    return found


def _returned_failures() -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for path in _modules():
        if _name(path) in _NOT_TOOLS:
            continue
        lines = sorted(
            node.lineno
            for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, ast.Return) and _failure_as_value(node)
        )
        if lines:
            found[_name(path)] = lines
    return found


def test_no_tool_failure_is_only_the_exception_text() -> None:
    assert _bare_raises() == []


def test_no_tool_returns_a_failure_as_its_result() -> None:
    found = _returned_failures()
    assert {name: found[name] for name in found if name not in UNMIGRATED} == {}


def test_the_unmigrated_list_names_only_modules_that_still_offend() -> None:
    assert UNMIGRATED - set(_returned_failures()) == set()
