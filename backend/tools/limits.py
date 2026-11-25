"""Per-call limits the shell and file tools enforce and their descriptions quote."""

from __future__ import annotations

#: Long enough for a real build or test suite; anything longer belongs in `start_command`.
SHELL_TIMEOUT_S = 300.0

#: What one shell result keeps, from the tail; a larger result is spilled to a file
#: (``tools/spill.py``).
SHELL_MAX_OUTPUT_CHARS = 100_000

#: The most characters one ``read_file`` page returns, so a page of a long file, or of a
#: saved tool result, cannot flood the context.
READ_PAGE_CHARS = 40_000
