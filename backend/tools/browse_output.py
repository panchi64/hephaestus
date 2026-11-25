"""A browser result as the model reads it: what the page says fenced as untrusted, and the
harness's error strings turned into failed calls.

Every browser tool but ``screenshot`` returns page text (the page after a click, its
accessibility tree, its console and network log, a script's value, its tabs' titles), all
of it written by whoever wrote the page. The harness reports a failure as a returned
string, so without this a refused or broken call reads as a successful one.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import cast

from pydantic_ai import ModelRetry, ToolReturn

from core.diagnostics import render_tool_error
from core.untrusted import wrap_untrusted

from .failures import failed, refused

#: Tools whose result carries no page text: an image and the line describing it.
_NO_PAGE_TEXT = frozenset({"screenshot"})

#: The line a navigation result opens with; the address is the browser's own record.
_URL_LINE = re.compile(r"\AURL: [^\n]*\n")

#: Tools whose successful result is the page's own text or a script's value.
_PAGE_VALUE_TOOLS = frozenset({"get_text", "execute_js"})

#: How the harness reports an action that failed on the page.
_ACTION_FAILED = re.compile(r"\AError: \w+ (?:timed out |failed: |loaded no page |reached a )")


def shaped_result(tool: str, result: object) -> object:
    """``result`` with its page text fenced, or the failure its error string reports raised.

    Raises:
        ToolFailed: the browser refused the call or it failed on the page.
        ModelRetry: the arguments named something that isn't there (a tab, a selector form).
    """
    if isinstance(result, ToolReturn):
        returned = cast(ToolReturn[object], result)
        if isinstance(returned.return_value, str) and tool not in _NO_PAGE_TEXT:
            text = _fenced(tool, _checked(tool, returned.return_value))
            return replace(returned, return_value=text)
        return returned
    if not isinstance(result, str):
        return result
    checked = _checked(tool, result)
    return checked if tool in _NO_PAGE_TEXT else _fenced(tool, checked)


def _fenced(tool: str, text: str) -> str:
    # Only a navigation opens with the harness's own URL line; any other result's first
    # line is the page's, however it reads.
    head = _URL_LINE.match(text) if tool == "navigate" else None
    if head is None:
        return wrap_untrusted(text, source=f"the page, through browse_{tool}")
    rest = text[head.end() :]
    return head.group(0) + wrap_untrusted(rest, source=f"the page, through browse_{tool}")


def _checked(tool: str, text: str) -> str:
    """``text`` when it is a result; the failure it reports raised when it is an error.

    A result that is the page's own text (``get_text``, a script's value) can open with
    anything, so for those only the harness's exact error shapes count as errors; and no
    error's words are ever shown unfenced, since some of them quote the page."""
    if tool == "execute_js" and text.startswith("JS error: "):
        raise failed(
            "the script threw",
            cause=_page_words(text.removeprefix("JS error: ")),
            hints=["fix the script and run it again"],
        )
    if _ACTION_FAILED.match(text) and text.startswith(f"Error: {tool} "):
        # Playwright's own words about the page: a timeout, a closed tab, a load that failed.
        raise failed(f"`browse_{tool}` failed on the page", cause=_page_words(text))
    if tool == "get_text" and text.startswith("Error getting text from '"):
        raise failed("`browse_get_text` failed on the page", cause=_page_words(text))
    if tool in _PAGE_VALUE_TOOLS or not text.startswith("Error"):
        return text
    if tool == "navigate":
        raise refused("the browser refused that address", cause=_page_words(text))
    raise ModelRetry(render_tool_error(f"`browse_{tool}` did not run", cause=_page_words(text)))


def _page_words(text: str) -> str:
    return wrap_untrusted(text, source="the browser's error")
