"""A tool's return value, of whatever shape, with its text fenced as untrusted."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import cast

from pydantic_ai import BinaryContent, ToolReturn

from core.untrusted import wrap_untrusted


def fenced_result(value: object, source: str) -> object:
    """``value`` with every piece of text in it fenced as coming from ``source``.

    Text is fenced as it is, structured data as its JSON, and images pass through: a
    model reads an image as an image, never as instructions in this prompt's voice.
    """
    if isinstance(value, ToolReturn):
        returned = cast(ToolReturn[object], value)
        return replace(returned, return_value=fenced_result(returned.return_value, source))
    if isinstance(value, BinaryContent):
        return value
    if isinstance(value, str):
        return wrap_untrusted(value, source=source)
    if isinstance(value, list):
        items = cast(list[object], value)
        if any(isinstance(item, BinaryContent) for item in items):
            return [fenced_result(item, source) for item in items]
    return wrap_untrusted(json.dumps(value, default=str, ensure_ascii=False), source=source)
