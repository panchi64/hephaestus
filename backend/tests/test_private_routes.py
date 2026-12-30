"""Every route says how it keeps the Private area shut.

A route is gated by a dependency, gated or filtered inside its handler, or exempt because
it serves no thread content. A route in none of the three fails here: gate it, or list it
with the reason.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import cast

from fastapi import FastAPI, Request, Response
from fastapi.dependencies.models import Dependant
from fastapi.routing import iter_route_contexts

from app import create_app
from routes.deps import private_gate, private_upload_gate

from ._accounted import assert_accounted

#: Path parameters each gate dependency resolves to a thread or a file.
_GATE_PARAMS = {
    private_gate: ("conversation_id", "snapshot_id", "artifact_id"),
    private_upload_gate: ("upload_id",),
}

#: Routes that refuse or filter private material themselves, and how.
_GATED_IN_HANDLER = {
    "GET /commands": "private_gate on the conversation_id query",
    "GET /projects/{project_id}/files": "private_gate on the conversation_id query",
    "GET /projects/{project_id}/file": "private_gate on the conversation_id query",
    "GET /conversations": "private threads left out while locked",
    "GET /backup/contents": "counts never include private rows",
    "GET /backup/manifest": "counts never include private rows",
    "POST /backup/export": "a group that can hold private rows needs the area open",
    "POST /backup/import": "needs the area open once a PIN is set",
    "GET /views/snapshots": "private_gate on the required conversation_id query",
    "GET /views/live/status": "requires the area open for the preview's thread",
    "DELETE,GET,HEAD,OPTIONS,PATCH,POST,PUT /previews/{token}/{path:path}": (
        "refused while the preview's thread is locked"
    ),
    "WS /previews/{token}/{path:path}": "refused, and closed once the thread locks",
    "GET /runs": "private runs left out while locked",
    "GET /runs/{run_id}": "requires the area open for the run's thread",
    "GET /runs/{run_id}/events": "requires the area open, and ends when it locks",
    "WS /stream": "the stream it carries is requested from its own route, listed here",
    "POST /runs/{run_id}/cancel": "requires the area open for the run's thread",
    "POST /runs/{run_id}/make-room": "requires the area open for the run's thread",
    "POST /runs/{run_id}/approve": "requires the area open for the run's thread",
    "GET /runs/{run_id}/trace": "requires the area open for the spans' thread",
    "GET /traces/background": "links to private threads stripped while locked",
    "POST /chat": "requires the area open for the body's thread and files",
    "POST /chat/regenerate": "requires the area open for the body's thread",
    "POST /chat/edit": "requires the area open for the body's thread",
    "POST /plugins/bridge/{method}": "chat.post refuses a private thread",
    "POST /plugins/bridge/confirmations/{confirmation_id}": "chat.post refuses a private thread",
    "GET /overview": "private threads and runs left out of the counts",
    "GET /corpus/sources": "counts leave private rows out while locked",
    "GET /corpus/stats": "counts leave private rows out while locked",
    "POST /corpus/sources/{source_id}/reindex": "count leaves private rows out while locked",
    "GET /uploads": "private files left out while locked",
    "POST /uploads": "a private file is refused while locked",
    "GET /channels/links": "links to private threads left out while locked",
    "GET /notifications": "while locked, one unnamed row stands for private threads that wait",
    "GET /notifications/stream": "while locked, only that row's changes and no private tick",
    "POST /notifications/read": "hidden notices are reached only through that row",
    "POST /notifications/read_all": "hidden notices are reached only through that row",
    "POST /notifications/unread": "hidden notices are reached only through that row",
    "POST /notifications/delete": "hidden notices are not touched",
    "POST /notifications/clear_read": "hidden notices are not touched",
    "GET /tasks": "a private thread's id is withheld while locked",
    "POST /tasks": "a private thread's id is withheld while locked",
    "PATCH /tasks/{task_id}": "a private thread's id is withheld while locked",
    "POST /tasks/{task_id}/approve": "a private thread's id is withheld while locked",
    "POST /tasks/drafts/{name}/publish": "a private thread's id is withheld while locked",
    "GET /tasks/{task_id}/runs": "runs in private threads left out while locked",
}

_EXEMPT: dict[str, str] = {}


def _exempt(reason: str, *routes: str) -> None:
    for route in routes:
        _EXEMPT[route] = reason


_exempt(
    "sign-in, the lock itself and first-run setup",
    "GET /auth/status",
    "POST /setup",
    "POST /setup/reset",
    "POST /auth/login",
    "POST /auth/logout",
    "POST /auth/lock",
    "GET /onboarding",
    "GET /onboarding/local-endpoints",
    "POST /onboarding/complete",
    "POST /onboarding/reopen",
    "GET /private/status",
    "POST /private/pin",
    "POST /private/unlock",
    "POST /private/lock",
    "PUT /private/relock",
)
_exempt(
    "service state and configuration",
    "GET /health",
    "GET /health/services",
    "GET /runtime",
    "GET /vm",
    "POST /vm/reset",
    "GET /offline",
    "PUT /offline",
    "GET /chat/settings",
    "PUT /chat/settings",
    "GET /models/providers",
    "GET /models/endpoints",
    "POST /models/endpoints",
    "GET /models/endpoints/{endpoint_id}",
    "GET /models/endpoints/{endpoint_id}/models",
    "POST /models/endpoints/{endpoint_id}/test",
    "PATCH /models/endpoints/{endpoint_id}",
    "DELETE /models/endpoints/{endpoint_id}",
    "GET /models/roles",
    "PUT /models/roles/{role}",
    "GET /models/choosable",
    "PUT /models/choosable",
    "GET /models/embedding/reindex",
    "POST /models/embedding/reindex",
    "GET /tools",
    "GET /tools/approval-scopes",
    "PUT /tools/{name}",
    "GET /search/providers",
    "POST /search/providers",
    "GET /search/providers/{provider_id}",
    "PATCH /search/providers/{provider_id}",
    "DELETE /search/providers/{provider_id}",
    "GET /discord/status",
    "PUT /discord/config",
)
_exempt(
    "credentials and connections the operator set up",
    "GET /credentials",
    "PUT /credentials/{service}",
    "DELETE /credentials/{service}",
    "GET /tokens/scopes",
    "GET /tokens",
    "POST /tokens",
    "DELETE /tokens/{token_id}",
    "GET /vault/state",
    "POST /vault/configure",
    "POST /vault/unlock",
    "POST /vault/lock",
    "POST /vault/logout",
    "GET /vault/entries",
    "POST /vault/entries",
    "PATCH /vault/entries/{entry_id}",
    "DELETE /vault/entries/{entry_id}",
    "GET /mcp/servers",
    "POST /mcp/servers",
    "PATCH /mcp/servers/{server_id}",
    "DELETE /mcp/servers/{server_id}",
    "POST /mcp/servers/{server_id}/connect",
    "PATCH /mcp/servers/{server_id}/tools/{tool_name}",
    "GET /integrations/presets",
    "GET /integrations",
    "POST /integrations",
    "PATCH /integrations/{integration_id}",
    "DELETE /integrations/{integration_id}",
    "POST /integrations/{integration_id}/test",
    "PATCH /integrations/{integration_id}/actions/{action_name}",
)
_exempt(
    "the workspace's own library, shared by every thread by design",
    "GET /agents",
    "GET /agents/drafts",
    "GET /agents/drafts/{name}",
    "POST /agents/drafts/{name}/publish",
    "DELETE /agents/drafts/{name}",
    "GET /agents/classes",
    "GET /agents/{agent_id}",
    "GET /agents/{agent_id}/document",
    "PUT /agents/{agent_id}/document",
    "GET /agents/{agent_id}/export",
    "POST /agents/import",
    "POST /agents",
    "PATCH /agents/{agent_id}",
    "POST /agents/{agent_id}/publish",
    "POST /agents/{agent_id}/unpublish",
    "DELETE /agents/{agent_id}",
    "PUT /agents/{agent_id}/model",
    "GET /agents/{subject_id}/revisions",
    "GET /agents/{subject_id}/revisions/changes",
    "GET /agents/{subject_id}/revisions/{number}",
    "POST /agents/{subject_id}/revisions/{number}/restore",
    "GET /skills",
    "GET /skills/platform",
    "GET /skills/drafts",
    "GET /skills/drafts/{name}",
    "POST /skills/drafts/{name}/publish",
    "DELETE /skills/drafts/{name}",
    "POST /skills/platform/{name}/enable",
    "POST /skills/platform/{name}/disable",
    "POST /skills",
    "POST /skills/import",
    "GET /skills/{skill_id}/document",
    "PUT /skills/{skill_id}/document",
    "GET /skills/{skill_id}",
    "PATCH /skills/{skill_id}",
    "PATCH /skills/{skill_id}/span",
    "POST /skills/{skill_id}/publish",
    "POST /skills/{skill_id}/unpublish",
    "POST /skills/{skill_id}/pin",
    "POST /skills/{skill_id}/unpin",
    "DELETE /skills/{skill_id}",
    "GET /skills/{skill_id}/export",
    "PUT /skills/{skill_id}/files/{relpath:path}",
    "GET /skills/{skill_id}/files/{relpath:path}",
    "DELETE /skills/{skill_id}/files/{relpath:path}",
    "GET /skills/{subject_id}/revisions",
    "GET /skills/{subject_id}/revisions/changes",
    "GET /skills/{subject_id}/revisions/{number}",
    "POST /skills/{subject_id}/revisions/{number}/restore",
    "GET /commands/workflows",
    "POST /commands/workflows",
    "GET /commands/workflows/{command_id}",
    "PATCH /commands/workflows/{command_id}",
    "DELETE /commands/workflows/{command_id}",
    "GET /memory",
    "POST /memory",
    "POST /memory/recall",
    "POST /memory/audit",
    "GET /memory/{memory_id}",
    "PATCH /memory/{memory_id}",
    "DELETE /memory/{memory_id}",
    "GET /tasks/drafts",
    "GET /tasks/drafts/{name}",
    "DELETE /tasks/drafts/{name}",
    "GET /tasks/templates",
    "POST /tasks/parse-schedule",
    "POST /tasks/hooks/{token}",
    "DELETE /tasks/{task_id}",
    "POST /tasks/{task_id}/run_now",
)
_exempt(
    "plugins: their own files and data, never a thread",
    "GET /plugins/builtin",
    "PUT /plugins/builtin/{name}",
    "GET /plugins/windows",
    "POST /plugins/{plugin_id}/windows/{window_id}/sessions",
    "GET /plugin-ui/{token}/{path:path}",
    "GET /plugins",
    "GET /plugins/drafts",
    "GET /plugins/drafts/{name}",
    "POST /plugins/drafts/{name}/publish",
    "DELETE /plugins/drafts/{name}",
    "GET /plugins/{plugin_id}",
    "GET /plugins/{plugin_id}/files",
    "POST /plugins/import",
    "GET /plugins/{plugin_id}/export",
    "POST /plugins/{plugin_id}/publish",
    "POST /plugins/{plugin_id}/unpublish",
    "DELETE /plugins/{plugin_id}/draft",
    "DELETE /plugins/{plugin_id}",
    "GET /plugins/{plugin_id}/secrets",
    "PUT /plugins/{plugin_id}/secrets/{name}",
    "DELETE /plugins/{plugin_id}/secrets/{name}",
    "GET /plugins/{subject_id}/revisions",
    "GET /plugins/{subject_id}/revisions/changes",
    "GET /plugins/{subject_id}/revisions/{number}",
    "POST /plugins/{subject_id}/revisions/{number}/restore",
)
_exempt(
    "mail, calendar and web content, none of it a thread's",
    "GET /media/remote-image",
    "DELETE /browser/profile",
    "GET /calendar/calendars",
    "POST /calendar/calendars",
    "PATCH /calendar/calendars/{calendar_id}",
    "DELETE /calendar/calendars/{calendar_id}",
    "POST /calendar/calendars/{calendar_id}/sync",
    "POST /calendar/sync",
    "GET /calendar/calendars/{calendar_id}/export",
    "POST /calendar/calendars/{calendar_id}/import",
    "GET /calendar/events",
    "GET /calendar/occurrences",
    "POST /calendar/events",
    "GET /calendar/events/{event_id}",
    "PATCH /calendar/events/{event_id}",
    "DELETE /calendar/events/{event_id}",
    "PATCH /calendar/events/{event_id}/occurrences",
    "DELETE /calendar/events/{event_id}/occurrences",
    "POST /calendar/parse",
    "GET /mail/accounts",
    "POST /mail/accounts",
    "PATCH /mail/accounts/{account_id}",
    "DELETE /mail/accounts/{account_id}",
    "POST /mail/accounts/{account_id}/probe",
    "GET /mail/accounts/{account_id}/folders",
    "GET /mail/accounts/{account_id}/labels",
    "POST /mail/accounts/{account_id}/labels",
    "PATCH /mail/accounts/{account_id}/labels",
    "DELETE /mail/accounts/{account_id}/labels",
    "PATCH /mail/messages/{message_id}/labels",
    "GET /mail/messages",
    "GET /mail/messages/{message_id}",
    "PATCH /mail/messages/{message_id}",
    "DELETE /mail/messages/{message_id}",
    "GET /mail/messages/{message_id}/suggestions",
    "POST /mail/send",
    "POST /mail/messages/{message_id}/reply",
    "GET /mail/style-profile",
    "PUT /mail/style-profile",
    "POST /mail/accounts/{account_id}/learn-style",
    "GET /mail/oauth/clients",
    "PUT /mail/oauth/clients/{service}",
    "POST /mail/oauth/start",
    "POST /mail/oauth/finish",
)
_exempt(
    "projects and the operator's own folders",
    "GET /projects",
    "POST /projects",
    "POST /projects/ensure",
    "GET /projects/{project_id}",
    "PATCH /projects/{project_id}",
    "DELETE /projects/{project_id}",
    "POST /projects/{project_id}/init-repo",
    "POST /projects/{project_id}/activate",
    "POST /projects/deactivate",
    "GET /host/file-picker",
    "POST /host/file-picker",
    "DELETE /host/file-picker",
    "POST /host/open",
    "POST /operator/folders/check",
    "POST /corpus/folders",
    "DELETE /corpus/folders/{source_id}",
    "POST /corpus/sources/{source_id}/rebuild",
)
_exempt(
    "the API's own documentation",
    "GET,HEAD /openapi.json",
    "GET,HEAD /docs",
    "GET,HEAD /docs/oauth2-redirect",
    "GET,HEAD /redoc",
)
_exempt(
    "removes without returning content",
    "POST /data/clear/{kind}",
    "DELETE /channels/links/{link_id}",
)


def _calls(dependant: Dependant) -> Iterator[object]:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _calls(sub)


def _routes(app: FastAPI) -> dict[str, bool]:
    """Every route as ``METHODS path``, and whether a dependency gates what it names."""
    found: dict[str, bool] = {}
    for context in iter_route_contexts(app.routes):
        dependant: object = getattr(context, "dependant", None)
        methods = cast("set[str] | None", getattr(context, "methods", None))
        path: object = getattr(context, "path", None)
        assert isinstance(path, str)
        # A mount or a plain Starlette route has no dependencies, so nothing gates it.
        gateable = isinstance(dependant, Dependant)
        verbs = ",".join(sorted(methods)) if methods else "WS" if gateable else "ANY"
        calls = set(_calls(dependant)) if gateable else set[object]()
        found[f"{verbs} {path}"] = any(
            gate in calls and any(f"{{{name}}}" in path for name in names)
            for gate, names in _GATE_PARAMS.items()
        )
    return found


def test_a_route_added_without_dependencies_is_listed():
    async def handler(_request: Request) -> Response:
        return Response()

    app = FastAPI(openapi_url=None)
    app.add_route("/raw/{conversation_id}", handler)
    app.mount("/files", FastAPI())
    assert _routes(app) == {"GET,HEAD /raw/{conversation_id}": False, "ANY /files": False}


def test_every_route_is_gated_or_says_why_not():
    routes = _routes(create_app())
    ungated = [route for route, gated in routes.items() if not gated]
    assert_accounted(ungated, [*_GATED_IN_HANDLER, *_EXEMPT])


def test_nothing_that_names_a_thread_or_file_is_exempt():
    names = [name for params in _GATE_PARAMS.values() for name in params]
    assert [r for r in _EXEMPT if any(f"{{{name}}}" in r for name in names)] == []
