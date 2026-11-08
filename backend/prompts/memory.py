"""The memory catalog (`MEM-4`), surfaced as a dynamic instruction.

The agent's ``~/memory/MEMORY.md`` rides first, capped; then the pinned memories as
``- <file>: <description>`` lines, sorted by file so the block keeps its bytes until the
pinned set changes; then a count of the rest.
"""

from __future__ import annotations

# ``{index}``, ``{pinned}`` and ``{others}`` are each empty or a section below.
MEMORY_CATALOG = """\
Your memory is the folder `~/memory`, which every conversation shares: one Markdown file \
per thing worth keeping (how the operator likes to be addressed, a standing preference, a \
fact about their setup or their work), opened by a frontmatter block with a one-line \
`description` and `pinned: true` or `false`. Save a memory when the operator tells you \
something they will want remembered, or asks you to remember it, and update the file \
that already covers a subject rather than adding a second one. Keep \
`~/memory/MEMORY.md` as the index, one line per file naming what it holds.{index}{pinned}{others}"""

# ``{text}`` is the index file, capped.
MEMORY_INDEX = """

The index, `~/memory/MEMORY.md`:
{text}"""

# ``{entries}`` is the pinned lines.
MEMORY_PINNED = """

Pinned memories are what the operator wants kept in mind in every conversation; follow \
them from your first reply, and read the file when a task depends on its details:
{entries}"""

# ``{count}`` is "N more memories".
MEMORY_OTHERS = """

The folder holds {count}. When the conversation touches something the operator may have \
told you before, search `~/memory` before asking again."""

# ``{entries}`` is ``- <description>: <content>`` lines, best match first.
MEMORY_RECALLED = """\
Memories matching the operator's message, from `~/memory` just now:

{entries}"""

# How many recalled memories a turn's prompt carries.
MEMORY_RECALLED_LIMIT = 3

# The cosine similarity a memory needs to ride a turn's prompt. Every memory with an
# embedding gets a dense score and any shared word ("my") gets a keyword one, so neither
# rank nor `matched_by` separates a real match. A starting point for common embedding
# models, not measured against the operator's.
MEMORY_RECALLED_SIMILARITY = 0.6

# How many pinned memories the catalog lists; the oldest pins past it are counted instead.
MEMORY_PINNED_LIMIT = 20

# How much of `MEMORY.md` the catalog carries; past it the index is cut at a line.
MEMORY_INDEX_CHARS = 6_000
