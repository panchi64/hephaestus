import { afterAll, beforeEach, expect, spyOn, test } from "bun:test";
import { flush } from "solid-js";
import { createInFlight } from "~/lib/inFlight";
import { toast } from "~/ui";
import { current, settle } from "~/ui/components/confirmState";
import type { Occurrence } from "./model";
import { deletionOf, removeEvent } from "./removeEvent";

const real = globalThis.fetch;
const success = spyOn(toast, "success").mockReturnValue(0);

/** Requests the backend has not answered yet. */
let out: { path: string; answer: () => void }[] = [];

beforeEach(() => {
  out = [];
  success.mockClear();
  Object.assign(globalThis, {
    fetch: (url: string, init?: RequestInit) =>
      new Promise<Response>((resolve) => {
        const { pathname, search } = new URL(String(url));
        out.push({
          path: `${init?.method ?? "GET"} ${pathname}${decodeURIComponent(search)}`,
          answer: () =>
            resolve(
              init?.method === "DELETE"
                ? new Response(null, { status: 204 })
                : Response.json({
                    id: "e1",
                    calendarId: "c1",
                    title: "Standup",
                    start: "2026-12-01T10:00:00Z",
                    end: "2026-12-01T10:30:00Z",
                    allDay: false,
                    rrule: "FREQ=DAILY",
                    changedDates: [],
                  }),
            ),
        });
      }),
  });
});

afterAll(() => {
  Object.assign(globalThis, { fetch: real });
  success.mockRestore();
});

const pause = async (): Promise<void> => {
  await new Promise((r) => setTimeout(r, 0));
  flush();
};

const shown = (): boolean => true;

const event = (id: string, recurring: boolean): Occurrence => ({
  id,
  eventId: id,
  calendarId: "c1",
  title: "Standup",
  description: "",
  location: "",
  start: "2026-12-22T10:00:00Z",
  end: "2026-12-22T10:30:00Z",
  allDay: false,
  recurrence: recurring ? "daily" : "none",
  recurring,
  originalStart: "2026-12-21T10:00:00Z",
  changed: recurring,
});

test("one date is deleted by its original start, wherever it was moved to", async () => {
  const busy = createInFlight<`delete:${string}`>();
  const done = removeEvent(event("e1", true), undefined, busy, shown);
  await pause();
  out[0]?.answer();
  await pause();
  settle("alternate");
  await pause();
  expect(out[1]?.path).toBe(
    "DELETE /calendar/events/e1/occurrences?originalStart=2026-12-21T10:00:00Z",
  );
  out[1]?.answer();
  expect(await done).toBe(true);
  expect(success).toHaveBeenCalledWith("Occurrence deleted");
});

test("a deletion is under way only while a request is out", async () => {
  const busy = createInFlight<`delete:${string}`>();
  const evt = event("e1", true);
  const done = removeEvent(evt, undefined, busy, shown);
  await pause();
  expect(busy.has(deletionOf(evt))).toBe(true);

  out[0]?.answer();
  await pause();
  expect(current()?.confirmLabel).toBe("Delete series");
  expect(busy.has(deletionOf(evt))).toBe(false);

  settle("confirm");
  await pause();
  expect(busy.has(deletionOf(evt))).toBe(true);
  expect(success).not.toHaveBeenCalled();

  out[1]?.answer();
  expect(await done).toBe(true);
  flush();
  expect(busy.has(deletionOf(evt))).toBe(false);
  expect(success).toHaveBeenCalledWith("Series deleted");
});

test("one event's slow deletion holds up no other's", async () => {
  const busy = createInFlight<`delete:${string}`>();
  const first = removeEvent(event("e1", false), undefined, busy, shown);
  await pause();
  settle("confirm");
  await pause();
  const second = removeEvent(event("e2", false), undefined, busy, shown);
  await pause();
  settle("confirm");
  await pause();
  expect(out.map((r) => r.path)).toEqual([
    "DELETE /calendar/events/e1",
    "DELETE /calendar/events/e2",
  ]);
  for (const request of out) request.answer();
  expect([await first, await second]).toEqual([true, true]);
});

test("a question answered with Cancel deletes nothing", async () => {
  const busy = createInFlight<`delete:${string}`>();
  const done = removeEvent(event("e1", false), undefined, busy, shown);
  await pause();
  settle("cancel");
  expect(await done).toBe(false);
  expect(out).toEqual([]);
});
