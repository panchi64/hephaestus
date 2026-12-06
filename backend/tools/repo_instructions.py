"""How much of a project's own `CLAUDE.md`/`AGENTS.md` reaches the agent.

These files ride a tool result into the conversation (``tools/briefing.py``) and stay in
its history until a compaction folds them, which is what makes an unbudgeted load
dangerous: a repository whose instruction file has grown to a couple of hundred kilobytes
(they do; they accrete) silently spends the window, and the only visible symptom is that
long threads start compacting early. The loader has no cap of its own, so the cap lives
here, on our side of the seam.

**Whole files are dropped before any file is cut.** Discovery hands them back
broadest-first and most-specific-last, which is also least-to-most relevant: the file
sitting in the directory the agent is actually working in is the one whose sentences it
needs, and half a broad file is worth less than none of it plus all of a narrow one. Only
when the most specific file *alone* overruns the budget is anything truncated — and then
it is truncated with a visible marker at a line boundary, because a brief that stops
mid-sentence reads as a corrupted instruction rather than a shortened one.

Bytes rather than tokens because that is what is actually being defended (a UTF-8 file on
disk) and because a byte cap needs no tokenizer to be exact. The number is a budget, not
an estimate, so nothing here is scaled or approximated.
"""

from __future__ import annotations

import asyncio
import hashlib
import stat
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

# The `<context-file>` framing is the capability's own; restating it here would drift.
from pydantic_ai_harness.repo_context import ContextFile
from pydantic_ai_harness.repo_context._loader import context_file_label, render_context_file

from services.home.within import link_text, parts_of, read_within, stat_within

#: Instruction filenames, in precedence order (the harness capability's default).
INSTRUCTION_FILENAMES = ("CLAUDE.md", "AGENTS.md")

#: How many bytes of one project's instruction files may ride a brief: roughly 4k tokens,
#: re-sent with the history on every request until a fold.
INSTRUCTIONS_BYTE_BUDGET = 16 * 1024

#: What replaces the cut tail. Addressed to the model, because the model is who has to
#: understand that the file continues and it has not been told the rest.
_TRUNCATION_NOTE = (
    "\n\n[This instruction file was cut here: it is larger on its own than the "
    "instruction budget for a request. Read the rest of it directly if you need it.]"
)


def _size(file: ContextFile) -> int:
    return len(file.content.encode("utf-8"))


def _truncate(file: ContextFile, budget: int) -> ContextFile:
    """The file cut to fit, at the last line boundary inside the budget, with the note
    appended. A cut that lands mid-line is worse than useless in an instruction file —
    half a rule reads as a whole one."""
    room = max(0, budget - len(_TRUNCATION_NOTE.encode("utf-8")))
    head = file.content.encode("utf-8")[:room].decode("utf-8", errors="ignore")
    newline = head.rfind("\n")
    if newline > 0:
        head = head[:newline]
    return replace(file, content=head + _TRUNCATION_NOTE)


def within_budget(files: list[ContextFile], budget: int) -> list[ContextFile]:
    """The files that fit, most-specific-last order preserved.

    Drops whole files from the *broad* end while the set overruns, which is the half of
    the rule that matters: dropping is lossless for what remains, truncating is not. The
    survivor is cut only if it is the last one standing and still too big.

    Each file is measured once and the running total is adjusted as files leave, rather
    than re-summed per iteration: the measurement is a full UTF-8 encode, and re-encoding
    a monorepo's whole instruction set once per dropped file is quadratic work over
    exactly the oversized input this function exists to handle.
    """
    kept = list(files)
    sizes = [_size(f) for f in kept]
    total = sum(sizes)
    while len(kept) > 1 and total > budget:
        total -= sizes.pop(0)
        _ = kept.pop(0)
    if kept and sizes[0] > budget:
        kept[0] = _truncate(kept[0], budget)
    return kept


async def repo_instruction_text(root: Path, *, budget: int = INSTRUCTIONS_BYTE_BUDGET) -> str:
    """The project's instruction files, budgeted and rendered, or ``""`` when it has none.

    No walk-up past ``root``: above a project is the operator's own home directory, so
    what is discovered here is what the project root itself carries.
    """
    return (await vetted_instruction_text(root, {}, budget=budget))[0]


async def vetted_instruction_text(
    root: Path,
    left_by_agent: Mapping[Path, frozenset[str]],
    *,
    budget: int = INSTRUCTIONS_BYTE_BUDGET,
) -> tuple[str, list[str]]:
    """:func:`repo_instruction_text` without any file whose content is one of the digests
    ``left_by_agent`` records for it, and the names of those set aside."""
    files, aside = await asyncio.to_thread(_instruction_files, root, left_by_agent)
    if not files:
        return "", aside
    blocks = (
        render_context_file(f, label=context_file_label(f.path, root))
        for f in within_budget(files, budget)
    )
    return "\n\n".join(blocks), aside


def _instruction_files(
    root: Path, left_by_agent: Mapping[Path, frozenset[str]]
) -> tuple[list[ContextFile], list[str]]:
    """The root's instruction files, each read with no link followed, except a link to
    another file directly in the root (``CLAUDE.md -> AGENTS.md``); one content loads
    once. The folder may be one the VM writes, so a link out of it is never read."""
    found: list[ContextFile] = []
    aside: list[str] = []
    seen: set[str] = set()
    for name in INSTRUCTION_FILENAMES:
        rel = name
        try:
            if stat.S_ISLNK(stat_within(root, name).st_mode):
                rel = link_text(root, name)
        except OSError:
            continue
        if parts_of(rel) is None or "/" in rel:
            continue
        read = read_within(root, rel)
        if read is None:
            continue
        raw = hashlib.sha256(read[0]).hexdigest()
        if raw in left_by_agent.get(root / name, ()) or raw in left_by_agent.get(root / rel, ()):
            aside.append(name)
            continue
        content = read[0].decode("utf-8", errors="replace")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        found.append(ContextFile(directory=root, path=root / rel, content=content))
    return found, aside
