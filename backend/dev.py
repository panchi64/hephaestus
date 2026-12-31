"""Development server entrypoint — ``uv run python dev.py``.

Applies the reload exclusions of ``core.devserver``, which plain ``uvicorn app:app
--reload`` lacks. Uvicorn starts through ``core.server`` so that Ctrl+C ends the app's open
streams instead of waiting on them; ``timeout_graceful_shutdown`` is the backstop for a
connection that is not ours to end. In production run ``python -m core.server``.
"""

from __future__ import annotations

from pathlib import Path

import uvicorn

from core.config import get_settings
from core.devserver import VM_ENVIRONMENT, reload_excludes
from core.server import GRACEFUL_SHUTDOWN_TIMEOUT_S, serve

BACKEND_DIR = Path(__file__).resolve().parent


def main() -> None:
    settings = get_settings()
    # `reload_excludes` drops a directory that doesn't exist when the reloader starts, and
    # these two may first be filled while it runs.
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (BACKEND_DIR / VM_ENVIRONMENT).mkdir(exist_ok=True)
    serve(
        uvicorn.Config(
            "app:app",
            host=settings.host,
            port=settings.port,
            reload=True,
            reload_dirs=[str(BACKEND_DIR)],
            reload_excludes=reload_excludes(settings.data_dir, BACKEND_DIR),
            timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_TIMEOUT_S,
        )
    )


if __name__ == "__main__":
    main()
