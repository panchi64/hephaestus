"""The calendar, memory and routine fixtures.

Each does nothing when its surface already holds rows: re-seeding happens whenever the
fixture pack changes, and must not pile up rows.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from devkit.instance import DEV_TIMEZONE
from devkit.seed.registry import SeedContext, fixture, json_object, rows


def _soon(days: int, hour: int) -> str:
    """A stamp in the instance's zone, ``days`` after the seed runs."""
    now = datetime.now(ZoneInfo(DEV_TIMEZONE))
    when = (now + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return when.isoformat()


@fixture("calendar", order=20)
async def seed_calendar(ctx: SeedContext) -> str:
    calendars = rows(await ctx.client.get("/calendar/calendars"))
    if not calendars:
        created = await ctx.client.post("/calendar/calendars", json={"name": "Personal"})
        if created.status_code not in (200, 201):
            return "could not create a calendar"
        calendar_id = str(json_object(created)["id"])
    else:
        calendar_id = str(calendars[0]["id"])

    if rows(await ctx.client.get("/calendar/events")):
        return "already populated"

    # Titles no eval scenario uses: scenarios post their own events, and a shared title
    # would list twice.
    events = [
        ("Sprint planning", 1, 10),
        ("Coffee with Priya", 2, 13),
        ("Quarterly report due", 5, 16),
    ]
    made = 0
    for title, days, hour in events:
        created = await ctx.client.post(
            "/calendar/events",
            json={
                "calendar_id": calendar_id,
                "title": title,
                "start": _soon(days, hour),
                "end": _soon(days, hour + 1),
                "timezone": DEV_TIMEZONE,
            },
        )
        made += created.status_code in (200, 201)
    return f"1 calendar, {made} events"


@fixture("memory", order=30)
async def seed_memory(ctx: SeedContext) -> str:
    if rows(await ctx.client.get("/memory")):
        return "already populated"
    memories = [
        (
            "Prefers concise answers with the reasoning shown only when it changes the result.",
            "How the operator likes answers",
            True,
        ),
        (
            "Works in Python and TypeScript; uses uv and bun rather than pip and npm.",
            "The operator's languages and package managers",
            False,
        ),
        (f"Is in the {DEV_TIMEZONE} timezone.", "The operator's timezone", False),
    ]
    made = 0
    for content, description, pinned in memories:
        created = await ctx.client.post(
            "/memory", json={"content": content, "description": description, "pinned": pinned}
        )
        made += created.status_code in (200, 201)
    return f"{made} memories"


@fixture("tasks", order=40)
async def seed_tasks(ctx: SeedContext) -> str:
    if rows(await ctx.client.get("/tasks")):
        return "already populated"
    created = await ctx.client.post(
        "/tasks",
        json={
            "kind": "agent",
            "title": "Morning briefing",
            "prompt": "Summarise what is on today and anything waiting on me.",
            # A seeded task that fired on its own would spend model calls, and money against
            # an endpoint behind HEPH_DEV_CHAT_*, on a schedule nobody set.
            "enabled": False,
            "schedule": {"type": "cron", "cron": "0 8 * * *"},
            "output": "notification",
        },
    )
    if created.status_code not in (200, 201):
        return f"could not create ({created.status_code})"
    return "1 task (disabled — it must not fire unattended)"
