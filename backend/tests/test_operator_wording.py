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


def _text(node: ast.AST) -> str:
    """The literal prose of an argument, without what an f-string interpolates."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else ""
    if isinstance(node, ast.JoinedStr):
        return "".join(_text(part) for part in node.values)
    if isinstance(node, ast.BinOp):
        return _text(node.left) + _text(node.right)
    return ""


def _messages() -> Iterator[str]:
    for package in _PACKAGES:
        for path in (_BACKEND / package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and _called(node) in _RAISED:
                    detail = [k.value for k in node.keywords if k.arg == "detail"]
                    yield from (_text(arg) for arg in (*node.args, *detail))


def test_error_messages_use_the_apps_words() -> None:
    worded = {text for text in _messages() if _OLD_WORDS.search(text)}
    assert_accounted(worded, _ALLOWED)
