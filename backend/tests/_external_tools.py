"""The external capability over the sample MCP server, for tests that call its tools."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from core.db import init_db, make_engine
from core.vault import Vault
from services.external_tools import ExternalTools, build_external_tools
from services.mcp.registry import STATUS_CONNECTED, McpServerView

OWNER = "operator"
SAMPLE_SERVER = str(Path(__file__).with_name("mcp_sample_server.py"))


async def wired_external() -> tuple[ExternalTools, McpServerView]:
    """The external capability with the sample MCP server registered and connected —
    built exactly as the app builds it, so what the tests drive is the real handle."""
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    external = build_external_tools(engine, vault)
    view = await external.mcp.register(
        OWNER, name="Sample", transport="stdio", command=sys.executable, args=[SAMPLE_SERVER]
    )
    assert view.status == STATUS_CONNECTED, view.last_error
    return external, view
