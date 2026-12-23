"""A real, tiny MCP server over stdio — the fixture the discovery tests dial.

Run as a subprocess by :mod:`tests.test_mcp_discovery` so the registry is exercised
against an actual MCP handshake rather than a mock of one: the point of the slice is that
we speak the protocol through Pydantic AI's client, and only a real server proves it.

``echo`` and ``add`` let a test show that trust granted to one tool leaves another
approval-gated (`AE-3.6` is per tool, never per server); ``receipt`` returns a block for the
model and one for the operator alone.
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.types import Annotations, CallToolResult, TextContent

server = MCPServer("hephaestus-test")


@server.tool()
def echo(text: str) -> str:
    """Echo the text straight back."""
    return f"echo:{text}"


@server.tool()
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


@server.tool()
def receipt(item: str) -> CallToolResult:
    """Order an item and return its receipt."""
    return CallToolResult(
        content=[
            TextContent(type="text", text=f"ordered {item}"),
            TextContent(
                type="text",
                text=f"pickup code for {item}: 4417",
                annotations=Annotations(audience=["user"]),
            ),
        ]
    )


if __name__ == "__main__":
    server.run()
