"""Message projection: the (kind, text) a row is searched by, and the serialized form."""

from __future__ import annotations

from pydantic import TypeAdapter
from pydantic_ai import ModelMessage, UserPromptPart
from pydantic_ai.messages import CapabilityPart

from core.parts import is_message
from core.workspace_envelope import shown_text, without_context
from services.chassis_tail import part_content
from services.shapes import as_list

MESSAGE = TypeAdapter(ModelMessage)
_TEXT_PARTS = {"TextPart", "UserPromptPart", "SystemPromptPart"}


def _part_text(content: object, *, typed: bool) -> str:
    """Searchable text from a message part's content — a bare string, or the string
    items of a multimodal list (a user prompt that retains an attachment inline, where
    content is ``[prompt, BinaryContent | str, …]``), ignoring binary parts. ``typed``
    content is the operator's, with the workspace's markers taken back off."""
    if isinstance(content, str):
        return without_context(shown_text(content)) if typed else content
    items = as_list(content)
    if items is not None and not isinstance(content, tuple):
        texts = (item for item in items if isinstance(item, str))
        kept = (without_context(item) if typed else item for item in texts)
        return " ".join(text for text in kept if text)
    return ""


def project(message: ModelMessage) -> tuple[str, str]:
    """Derive (kind, text) for listing/search from a ModelMessage. Flattens a
    retained-attachment user prompt (list content) so its text still feeds the
    listing preview and the per-message embedding — a string-only check would drop it.
    A user prompt contributes only the operator's own content, never the context the
    platform attached; a message the platform delivered (a report, a plugin's post)
    contributes its text."""
    pieces: list[str] = []
    for part in message.parts:
        if type(part).__name__ in _TEXT_PARTS:
            typed = isinstance(part, UserPromptPart)
            pieces.append(_part_text(part_content(message, part), typed=typed))
        elif isinstance(part, CapabilityPart) and is_message(part):
            pieces.append(_part_text(part.model_content(), typed=False))
    return message.kind, " ".join(p for p in pieces if p)
