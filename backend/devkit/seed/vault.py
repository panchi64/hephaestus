"""A password vault with made-up entries: the agent is offered the vault tools only once a
vault exists, so without one nothing that asks for a secret can be seen or measured."""

from __future__ import annotations

from devkit.seed.registry import SeedContext, fixture, json_object

PASSPHRASE = "fixture-vault"

_ENTRIES = (
    {
        "name": "Grafana",
        "username": "alex.ops",
        "url": "https://grafana.northwind.example",
        "password": "fixture-grafana",
    },
    {
        "name": "CloudHost",
        "username": "alex@northwind.example",
        "url": "https://cloudhost.example",
        "password": "fixture-cloudhost",
    },
)


@fixture("vault", order=26)
async def seed_vault(ctx: SeedContext) -> str:
    state = await ctx.client.get("/vault/state")
    if state.is_error:
        return f"could not read the vault ({state.status_code})"
    if json_object(state)["configured"]:
        return "already populated"
    created = await ctx.client.post("/vault/configure", json={"passphrase": PASSPHRASE})
    if created.is_error:
        return f"could not create the vault ({created.status_code})"
    for entry in _ENTRIES:
        added = await ctx.client.post("/vault/entries", json=entry)
        if added.is_error:
            return f"could not add an entry ({added.status_code})"
    return f"{len(_ENTRIES)} entries"
