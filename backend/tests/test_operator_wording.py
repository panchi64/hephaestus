"""HTTP error details and domain errors are read by the operator, so they use the app's words."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from core import exceptions
from tests._accounted import assert_accounted

_BACKEND = Path(__file__).resolve().parents[1]
_PACKAGES = ("agent", "core", "harness", "plugins", "routes", "services")
_RAISED = {
    "HTTPException",
    "gone",
    *(name for name in vars(exceptions) if name.endswith("Error")),
}
_OLD_WORDS = re.compile(
    r"\b(conversations?|chats?(?! model)|the agent|director(y|ies)|workspaces?|utility|"
    + r"embedding model|(?<!search )providers?)\b",
    re.IGNORECASE,
)

_WHOLE_INSTALL = "workspace here is the whole install"
_MODEL_TOO = "also read by the model, so rewording it needs an eval run"
_FIELD = "names a field or key, not prose"

#: Messages that keep one of the words.
_ALLOWED: dict[str, str] = {
    "The workspace couldn't be opened. ": _WHOLE_INSTALL,
    "The workspace database is intact, so it can't be reset.": _WHOLE_INSTALL,
    "The workspace is unlocked, so it can't be reset.": _WHOLE_INSTALL,
    ": no such chat preference": _MODEL_TOO,
    ": not a setting; keys start with model., chat. or skill.": _FIELD,
    "couldn't reach endpoint  to validate the embedding model": _MODEL_TOO,
    "egress is granted to a workspace; none was named": "a programming error, never shown",
    "workspace": _FIELD,
    "workspace is one of shared, isolated, own": _FIELD,
}


def _called(node: ast.Call) -> str:
    func = node.func
    return func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")


def _text(node: ast.AST, constants: dict[str, ast.expr]) -> str:
    """The literal prose of an argument, without what an f-string interpolates."""
    match node:
        case ast.Constant(value=str(value)):
            return value
        case ast.Name(id=name) if name in constants:
            return _text(constants[name], {})
        case ast.JoinedStr(values=parts):
            return "".join(_text(part, constants) for part in parts)
        case ast.BinOp(left=left, right=right):
            return _text(left, constants) + _text(right, constants)
        case _:
            return ""


def _constants(module: ast.Module) -> dict[str, ast.expr]:
    return {
        target.id: node.value
        for node in module.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def _worded(module: ast.Module) -> Iterator[str]:
    constants = _constants(module)
    for node in ast.walk(module):
        if isinstance(node, ast.Call) and _called(node) in _RAISED:
            detail = [k.value for k in node.keywords if k.arg == "detail"]
            yield from (_text(arg, constants) for arg in (*node.args, *detail))


def _messages() -> Iterator[str]:
    for package in _PACKAGES:
        for path in (_BACKEND / package).rglob("*.py"):
            yield from _worded(ast.parse(path.read_text()))


def test_a_message_held_in_a_constant_is_read() -> None:
    module = ast.parse('_NONE = "This chat is gone."\nraise HTTPException(404, detail=_NONE)')
    assert "This chat is gone." in set(_worded(module))


def test_error_messages_use_the_apps_words() -> None:
    worded = {text for text in _messages() if _OLD_WORDS.search(text)}
    assert_accounted(worded, _ALLOWED)
