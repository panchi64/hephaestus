"""What an MCP server returned for the operator alone (``annotations.audience: ["user"]``).

Pydantic AI keeps these blocks from the model and records them in the tool result's
metadata. This reads them for the work log, live and on reload.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic_ai import BinaryContent, ToolReturn
from pydantic_ai.mcp import EmbeddedResource, ResourceLink, get_mcp_tool_result_metadata

from core.envelopes import ContentPart

#: The most operator-only text one call shows; the frame and every read of the thread carry it.
MAX_OPERATOR_TEXT_CHARS = 20_000

_SOURCE = "MCP server, for you only"


@dataclass(frozen=True)
class OperatorBlocks:
    #: None when there was no text, like ``core.envelopes.result_parts``.
    parts: list[ContentPart] | None = None
    #: Not yet held to the work log's image limit.
    images: list[BinaryContent] = field(default_factory=list[BinaryContent])


def operator_blocks(metadata: object) -> OperatorBlocks:
    """The operator-only blocks recorded in a tool result's ``metadata``."""
    # The accessor takes a result, and a script's stored call is a plain dict.
    recorded = get_mcp_tool_result_metadata(ToolReturn(return_value=None, metadata=metadata))
    if recorded is None:
        return OperatorBlocks()
    texts: list[str] = []
    images: list[BinaryContent] = []
    for block in recorded.user_content:
        content = block.content
        if isinstance(content, EmbeddedResource):
            content = content.content
        if isinstance(content, BinaryContent) and content.media_type.startswith("image/"):
            images.append(content)
        elif isinstance(content, BinaryContent):
            texts.append(f"[{content.media_type} content, not shown]")
        elif isinstance(content, ResourceLink):
            texts.append(f"{content.title or content.name}: {content.uri}")
        else:
            texts.append(content)
    return OperatorBlocks(parts=_parts("\n\n".join(texts).strip()), images=images)


def _parts(text: str) -> list[ContentPart] | None:
    if not text:
        return None
    if len(text) > MAX_OPERATOR_TEXT_CHARS:
        text = f"{text[:MAX_OPERATOR_TEXT_CHARS]}\n[The rest is not shown.]"
    return [ContentPart(kind="untrusted", text=text, source=_SOURCE)]
