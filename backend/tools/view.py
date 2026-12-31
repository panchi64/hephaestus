"""View tools — the agent shows the operator what it built, in one versioned View.

A conversation has a single **View**: a canvas beside the chat that holds a history
of **versions** to compare against, optionally fronted by a live, interactive
**head**. A ``show`` is the only thing that mints a version: it captures the
conversation's session folder as a new version (the version's *code*, via
``services/workspace_history``) and stamps **how it previews**:

- ``show(file=…)`` captures the file's bytes as the version's preview (via
  ``services/artifacts``) — an image, an HTML page, a snippet — rendered by kind.
- ``show(serve=…)`` runs a server in the conversation's VM and emits ``view.live`` —
  the backend reverse-proxies it into a sandboxed iframe — overlaid on the version.

Every version is one ``view.snapshot`` event carrying its preview descriptor; the
session tree behind it is the comparable, diffable code. If the VM or the version store
isn't wired into the run, the call fails as unavailable.
"""

from __future__ import annotations

import asyncio
import logging

from pydantic_ai import FunctionToolset, ModelRetry, RunContext, ToolFailed
from pydantic_ai.workspaces import WorkspaceUnavailableError

from core.diagnostics import render_tool_error
from runs import ViewLive, ViewLiveStopped, ViewSnapshot
from services.artifacts import ArtifactStore
from services.home.paths import SESSION
from services.home.scratch import ScratchDirs
from services.sandbox import SandboxError
from services.vm import Previews, VMError
from services.workspace_history import SnapshotView, WorkspaceHistoryStore, format_show_result

from .deps import RunDeps
from .emit import RunEventEmitted
from .failures import WorkspaceFailure, failed, unavailable
from .home_workspace import run_machine

logger = logging.getLogger(__name__)


def _no_live_view() -> ToolFailed:
    return unavailable(
        "the live view is unavailable: your computer is not available right now",
        hints=["tell the operator your computer is unavailable"],
    )


async def _capture_version(
    ctx: RunContext[RunDeps],
    scratch: ScratchDirs,
    *,
    title: str | None,
    preview_artifact_id: str | None,
    preview_kind: str | None,
) -> SnapshotView:
    """Capture the sandbox workspace as a new View version stamped with its preview,
    and emit the ``view.snapshot`` event. The caller has already guarded that the
    version store is wired."""
    history = ctx.deps.caps.get_optional(WorkspaceHistoryStore)
    assert history is not None  # guarded by the caller
    folder = scratch.acquire(ctx.deps.scratch_key)
    files = await asyncio.to_thread(folder.collect_text_files, scratch.walk_excludes)
    snapshot = await history.capture(
        ctx.deps.owner_id,
        ctx.deps.scratch_key,
        run_id=ctx.deps.run.id,
        files=files,
        title=title,
        preview_artifact_id=preview_artifact_id,
        preview_kind=preview_kind,
    )
    _ = await ctx.emit(
        RunEventEmitted(
            body=ViewSnapshot(
                conversation_id=ctx.deps.scratch_key,
                snapshot_id=snapshot.id,
                title=snapshot.title,
                created_at=snapshot.created_at,
                files_changed=snapshot.files_changed,
                summary=snapshot.summary,
                preview_kind=snapshot.preview_kind,
                preview_artifact_id=snapshot.preview_artifact_id,
            )
        )
    )
    return snapshot


async def _show_file(ctx: RunContext[RunDeps], file: str, title: str | None) -> str:
    """Mint a new View version whose preview is a file the agent produced: capture the
    file's bytes (the rendered preview) and the workspace tree (the version's code)."""
    scratch = ctx.deps.caps.get_optional(ScratchDirs)
    store = ctx.deps.caps.get_optional(ArtifactStore)
    history = ctx.deps.caps.get_optional(WorkspaceHistoryStore)
    if scratch is None or store is None or history is None:
        raise unavailable("the view is not available in this run")
    try:
        content = scratch.acquire(ctx.deps.scratch_key).read_file(file)
    except (SandboxError, OSError) as exc:
        raise failed(f"could not read {file!r}", cause=str(exc)) from exc
    artifact = await store.publish(
        ctx.deps.owner_id,
        ctx.deps.scratch_key,
        filename=file.rsplit("/", 1)[-1],
        content=content,
        title=title,
        run_id=ctx.deps.run.id,
    )
    try:
        snapshot = await _capture_version(
            ctx,
            scratch,
            title=title or artifact.filename,
            preview_artifact_id=artifact.id,
            preview_kind=artifact.kind,
        )
    except Exception:  # a history failure must never break the turn
        logger.warning("view version capture failed", exc_info=True)
        return f"Showed '{title or artifact.filename}', but couldn't record a comparable version."
    return format_show_result(snapshot, artifact.kind)


async def _show_live(
    ctx: RunContext[RunDeps],
    serve: list[str],
    port: int | None,
    path: str | None,
    title: str | None,
) -> str:
    """Run a server as the View's live, interactive head — overlaying a fresh version
    of the workspace, so the head's code is recorded and comparable like any other."""
    previews = ctx.deps.caps.get_optional(Previews)
    if previews is None:
        raise _no_live_view()
    if port is None:
        raise ModelRetry(
            render_tool_error(
                "`serve` was passed without a `port`",
                hints=["pass the `port` the server listens on"],
            )
        )
    try:
        spec, rules = await run_machine(ctx.deps)
        handle = await previews.start(
            ctx.deps.workspace_key,
            spec,
            working_dir=SESSION.path,
            command=serve,
            port=port,
            rules=rules,
        )
    except WorkspaceFailure as exc:
        raise exc.failure from exc
    except (VMError, WorkspaceUnavailableError) as exc:
        raise failed("the live server did not start", cause=str(exc)) from exc
    # Announce the running head first — point the iframe at the entry path so a static
    # server whose root would list the directory (`python -m http.server` with no
    # `index.html`) renders the page instead.
    url = handle.url_for(path)
    _ = await ctx.emit(
        RunEventEmitted(
            body=ViewLive(
                conversation_id=ctx.deps.scratch_key,
                url=url,
                title=title,
                command=" ".join(handle.command),
                port=port,
            )
        )
    )
    # A live head overlays the latest version; capture one now (auto preview — the
    # frontend renders the running server) so the head has real, comparable code behind
    # it. Best-effort and *after* the live event: a capture failure must never orphan
    # the already-running server or hide it from the operator. The live head carries no
    # static preview, so it folds no separate version chip — the LIVE chip represents it.
    scratch = ctx.deps.caps.get_optional(ScratchDirs)
    if scratch is not None and ctx.deps.caps.get_optional(WorkspaceHistoryStore) is not None:
        try:
            _ = await _capture_version(
                ctx, scratch, title=title, preview_artifact_id=None, preview_kind=None
            )
        except Exception:  # history is best-effort, never break the turn
            logger.warning("live-view version capture failed", exc_info=True)
    return f"Live view running at {url} (serving '{' '.join(handle.command)}')."


def view_toolset() -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool
    async def show(
        ctx: RunContext[RunDeps],
        title: str | None = None,
        file: str | None = None,
        serve: list[str] | None = None,
        port: int | None = None,
        path: str | None = None,
        stop: bool = False,
    ) -> str:
        """Shows the operator something you built in this conversation's View: a panel
        beside the chat that keeps every version you show, so they can step back and
        compare.

        Use it when seeing the result beats reading about it: a page, a chart, an image,
        a running app. Show it once it works, then tell the operator in a line what they
        are looking at rather than describing it at length. Each call records a new
        version, so show meaningful milestones rather than every small edit. It is for
        showing a result, not for storing data or handing over a file.

        Pass exactly one of:
        - `file`: a file you made, as a path relative to `~/session` (`chart.png`,
          `site/index.html`). It renders by kind: an HTML page, an image, a code
          snippet. Only that one file is captured, so a page that loads scripts or
          styles from neighboring files needs them inlined, or `serve` instead. The
          page is sandboxed without browser storage, so what the operator enters in it
          is gone when it reloads. A project file has to be copied into `~/session` first.
        - `serve` with `port`: the argv of a server to run from `~/session`
          (`["python", "-m", "http.server", "8000"]`) and the port it listens on. It
          becomes the View's live, interactive head, replacing any server already shown
          here, and the call returns once the server answers. The View serves it under
          a path of its own: write `{base}` where the server takes a base path
          (`["npx", "vite", "--port", "5173", "--base", "{base}"]`), or read it from
          `$PREVIEW_BASE` in its config (Next's `basePath`), and its root-relative
          assets and hot reload work there. For a server that takes a base path
          nowhere, load assets by relative URL, since a root-relative `/app.js` misses.
          If its root would show a directory listing, pass `path` for the entry page
          (`index.html`).
        - `stop=true`: stops the live server, when the operator is done with it or asks.
          The saved versions stay. A new `serve` replaces a running server on its own.

        Returns a short confirmation, or fails with the reason it could not show the
        result: a missing file, or the server's own log when it exited without serving.

        Args:
            title: A short label for this version, shown in the View.
            file: The file to show, relative to `~/session`.
            serve: The server's argv, one list item per argument.
            port: The port the server listens on. Required with `serve`.
            path: The page to open on the live server, relative to its root.
            stop: Stop the live server instead of showing something.
        """
        if (file is not None) + (serve is not None) + stop != 1:
            raise ModelRetry(
                render_tool_error(
                    "pass exactly one of `file`, `serve` or `stop`",
                    hints=[
                        "`file` shows a file you made; `serve` runs a live server; "
                        + "`stop` ends it"
                    ],
                )
            )
        if stop:
            return await _stop_live(ctx)
        if serve is not None:
            return await _show_live(ctx, serve, port, path, title)
        assert file is not None  # narrowed by the exactly-one check above
        return await _show_file(ctx, file, title)

    return toolset


async def _stop_live(ctx: RunContext[RunDeps]) -> str:
    previews = ctx.deps.caps.get_optional(Previews)
    if previews is None:
        raise _no_live_view()
    await previews.stop(ctx.deps.workspace_key)
    _ = await ctx.emit(RunEventEmitted(body=ViewLiveStopped(conversation_id=ctx.deps.scratch_key)))
    return "Stopped the live view."
