"""Gmail's labels as its IMAP server reports them, and the mailbox-name encoding they use."""

from __future__ import annotations

import base64
import re

#: Advertised by servers that answer ``X-GM-LABELS``.
GMAIL_CAPABILITY = "X-GM-EXT-1"
LABELS_ITEM = "X-GM-LABELS"

_ITEM = re.compile(rf"{LABELS_ITEM} \(")
_TOKEN = re.compile(r'\s*(?:"(?P<quoted>(?:[^"\\]|\\.)*)"|(?P<atom>[^\s()"]+))')
_LITERAL = re.compile(r"\{\d+\}$")
_ESCAPED = re.compile(r"\\(.)")
_SHIFTED = re.compile(r"&([^-]*)-")


def own_labels(lines: list[object], message: bytes) -> tuple[str, ...]:
    """The labels the operator made, out of one FETCH response.

    ``message`` is the email in that response, which is skipped: its sender could have
    written something that reads as a label list.
    """
    text = "\n".join(
        line.decode("utf-8", "replace") if isinstance(line, bytes | bytearray) else str(line)
        for line in lines
        if line != message
    )
    start = _ITEM.search(text)
    if start is None:
        return ()
    names: list[str] = []
    position = start.end()
    while token := _TOKEN.match(text, position):
        position = token.end()
        quoted = token.group("quoted")
        name = token.group("atom") if quoted is None else _ESCAPED.sub(r"\1", quoted)
        if quoted is None and _LITERAL.match(name):
            # The name itself is the next line.
            name, _, _ = text[position + 1 :].partition("\n")
            position += 1 + len(name)
        # Gmail's own labels start with a backslash, as in `\Inbox`.
        if name and not name.startswith("\\"):
            names.append(decode_name(name))
    return tuple(sorted(names, key=str.casefold))


def decode_name(name: str) -> str:
    """A mailbox name out of IMAP's modified UTF-7 (RFC 3501 §5.1.3). One that isn't valid
    is returned as it came."""

    def shifted(match: re.Match[str]) -> str:
        encoded = match.group(1)
        if not encoded:
            return "&"
        padded = encoded.replace(",", "/") + "=" * (-len(encoded) % 4)
        return base64.b64decode(padded, validate=True).decode("utf-16-be")

    try:
        return _SHIFTED.sub(shifted, name)
    except ValueError:
        return name
