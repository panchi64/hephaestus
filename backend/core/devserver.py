"""Keeps the development reloader off runtime state.

The reloader watches the working directory for ``*.py``, and three directories under it
aren't source: ``data/`` (what the running app writes), ``.venv``, and ``.venv-vm``, which
the agent fills when it works on this repository. A ``*.py`` written into one restarts the
server mid-request, with no error to say why.

``dev.py`` starts uvicorn with the exclusions built here. Plain ``uvicorn app:app
--reload`` has none, so the app asks this module whether it was started that way.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from pathlib import Path

# The Python environment the agent's VM makes in a project (`services/vm/guest.py`).
VM_ENVIRONMENT = ".venv-vm"

UNGUARDED_RELOAD_WARNING = (
    "auto-reload is watching runtime state: anything the app writes under %s will "
    "restart this server mid-request, which looks like the work dying for no reason. "
    "Start the dev server with `uv run python dev.py` instead."
)


def reload_excludes(data_dir: Path, root: Path) -> list[str]:
    """Absolute paths of the existing directories the reloader must ignore.

    Uvicorn takes any other entry for a filename glob: a relative one matches nothing, and
    an absolute one for a missing directory makes ``Path.match`` raise on Python 3.14 at
    the first file change.
    """
    candidates = (data_dir, root / ".venv", root / VM_ENVIRONMENT)
    return [str(path) for path in candidates if path.is_dir()]


def _flag_values(argv: Iterable[str], flag: str) -> Iterator[str]:
    """Every value given to ``flag``, in both ``--flag value`` and ``--flag=value`` form."""
    argv = list(argv)
    for index, arg in enumerate(argv):
        if arg == flag and index + 1 < len(argv):
            yield argv[index + 1]
        elif arg.startswith(f"{flag}="):
            yield arg.split("=", 1)[1]


def reload_watches_runtime_state(argv: list[str], data_dir: Path) -> bool:
    """Whether this process runs under a reloader that still watches ``data_dir``.

    ``dev.py`` enables reload in code, so ``--reload`` on the command line means it was
    bypassed. Only an absolute ``--reload-exclude`` covering ``data_dir`` counts as a
    guard, since uvicorn silently ignores a relative one.
    """
    if "--reload" not in argv:
        return False
    for raw in _flag_values(argv, "--reload-exclude"):
        excluded = Path(raw)
        if excluded.is_absolute() and (excluded == data_dir or excluded in data_dir.parents):
            return False
    return True
