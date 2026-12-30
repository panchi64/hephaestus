"""HTTP error details and domain errors are read by the operator, so they use the app's words."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from tests._accounted import assert_accounted

_BACKEND = Path(__file__).resolve().parents[1]
_PACKAGES = ("agent", "core", "harness", "plugins", "routes", "services")
_OLD_WORDS = re.compile(
    r"\b(conversations?|chats?(?! model)|(?<!browser )(?<!sign-in )sessions?|the agent|"
    + r"automat(on|ons|a)|director(y|ies)|workspaces?|utility|(main|helper|embedding) models?|"
    + r"(un)?fold(s|ed|ing)?|(?<!search )(?<!mail )(?<!identity )providers?)\b",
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
    "the agent  is gone": "an agent definition from Settings, which the name picks out",
    "this account has no JMAP session URL configured": "a JMAP session is the protocol's own term",
    "the provider rejected this account's authorization — reconnect it": (
        "the mail provider, and " + _MODEL_TOO
    ),
    "spawn without `model`; the agent runs on its default": _MODEL_TOO,
    "no such file in the workspace: ": _MODEL_TOO,
    "can't write  in the workspace: ": _MODEL_TOO,
    " escapes the sandbox workspace: ": _MODEL_TOO,
    " is outside the plugin's directory": _MODEL_TOO,
    "'s git directory is not one its project registered": _MODEL_TOO,
    "Another worktree conversation is currently working in this project. "
    + "Finish or merge that one first.": _MODEL_TOO,
    "all  VMs are busy with other conversations; try again shortly": _MODEL_TOO,
    "the conversation's machine is gone": _MODEL_TOO,
    "the conversation's machine did not answer: ": _MODEL_TOO,
    "too many folders to mount: this conversation needs  separate folder shares, and a VM "
    + " holds at most . Each project it may write takes two, one of them for its git folder; "
    + "releasing the write lease on a project it no longer needs, or the operator removing a "
    + "folder they added, frees them": _MODEL_TOO,
    "too many folders to mount: the  folder shares this conversation needs don't fit the "
    + "VM's boot settings ": _MODEL_TOO,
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
        case ast.IfExp(body=body, orelse=orelse):
            return f"{_text(body, constants)} / {_text(orelse, constants)}"
        case _:
            return ""


def _constants(module: ast.Module) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for node in module.body:
        match node:
            case ast.Assign(targets=targets, value=value):
                found |= {t.id: value for t in targets if isinstance(t, ast.Name)}
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value):
                found[name] = value
            case _:
                pass
    return found


def _raised(modules: Sequence[ast.Module]) -> set[str]:
    """The calls whose arguments reach the operator: HTTP errors and our own exceptions."""
    classes = [n for m in modules for n in ast.walk(m) if isinstance(n, ast.ClassDef)]
    bases = {c.name: [ast.unparse(b).rsplit(".", 1)[-1] for b in c.bases] for c in classes}
    own: set[str] = set()
    while found := {
        name
        for name, parents in bases.items()
        if name not in own and any(p in own or p.endswith(("Error", "Exception")) for p in parents)
    }:
        own |= found
    return {"HTTPException", "gone", *own}


def _worded(module: ast.Module, raised: set[str]) -> Iterator[str]:
    constants = _constants(module)
    for node in ast.walk(module):
        if isinstance(node, ast.Call) and _called(node) in raised:
            detail = [k.value for k in node.keywords if k.arg == "detail"]
            yield from (_text(arg, constants) for arg in (*node.args, *detail))


def _messages() -> Iterator[str]:
    modules = [
        ast.parse(path.read_text())
        for package in _PACKAGES
        for path in (_BACKEND / package).rglob("*.py")
    ]
    raised = _raised(modules)
    for module in modules:
        yield from _worded(module, raised)


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ('_M = "This chat is gone."\nraise HTTPException(404, detail=_M)', True),
        ('_M: Final = "This chat is gone."\nraise HTTPException(404, detail=_M)', True),
        ('raise HTTPException(404, "Gone." if x else "This chat is gone.")', True),
        ('class A(ValueError): ...\nclass B(A): ...\nraise B("This session is gone.")', True),
        ('raise HTTPException(409, "The helper model can\'t fold that.")', True),
        ('raise HTTPException(409, "The browser session ended in that folder.")', False),
        ('log("This chat is gone.")', False),
    ],
)
def test_what_counts_as_a_message(source: str, found: bool) -> None:
    module = ast.parse(source)
    worded = _worded(module, _raised([module]))
    assert any(_OLD_WORDS.search(text) for text in worded) is found


def test_error_messages_use_the_apps_words() -> None:
    worded = {text for text in _messages() if _OLD_WORDS.search(text)}
    assert_accounted(worded, _ALLOWED)
