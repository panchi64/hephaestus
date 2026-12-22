import { expect, test } from "bun:test";
import type { Calendar } from "./model";
import { calendarSync, failureText, overallSync } from "./syncState";

const now = new Date("2026-12-22T12:00:00Z");

const calendar = (name: string, over: Partial<Calendar> = {}): Calendar => ({
  id: name,
  name,
  tone: "nominal",
  synced: false,
  readOnly: false,
  ...over,
});

const home = calendar("Home");
const work = calendar("Work", {
  synced: true,
  lastSyncedAt: "2026-12-22T10:00:00Z",
});
const team = calendar("Team", {
  synced: true,
  lastSyncedAt: "2026-12-20T12:00:00Z",
});

test("a calendar that isn't linked is local only, never a fault", () => {
  const local = { label: "Local only", tone: "dim" } as const;
  expect(calendarSync(home, [], now)).toEqual(local);
  expect(overallSync([home], [], now)).toEqual(local);
  expect(overallSync([home, work], [], now)).toEqual({
    label: "Synced 2h ago",
    tone: "bright",
  });
});

test("a failed sync reads as one, whatever synced before", () => {
  const failed = { label: "Sync failed", tone: "alert" } as const;
  const failures = [{ id: "Work", name: "Work", reason: "HTTP 401" }];
  expect(calendarSync(work, failures, now)).toEqual({
    ...failed,
    reason: "HTTP 401",
  });
  // Another calendar may carry the same name.
  const namesake = { ...team, name: "Work" };
  expect(calendarSync(namesake, failures, now).label).toBe("Synced 2d ago");
  expect(overallSync([home, work, team], failures, now)).toEqual(failed);
  expect(failureText(failures)).toBe("Couldn't sync Work: HTTP 401");
});

test("the oldest sync speaks for all, and one that never ran comes first", () => {
  expect(overallSync([work, team], [], now).label).toBe("Synced 2d ago");
  const unsynced = calendar("New", { synced: true });
  expect(overallSync([work, unsynced], [], now).label).toBe("Not synced yet");
  expect(overallSync([], [], now).label).toBe("No calendars");
});
