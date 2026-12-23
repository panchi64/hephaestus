import { afterAll, beforeAll, expect, test } from "bun:test";
import { createRouter, memoryHistory } from "@solidjs/router";
import {
  children,
  createComponent,
  createEffect,
  createRoot,
  flush,
} from "solid-js";
import { deleteEvent, deleteOccurrence, useCalendarEvents } from "./data";
import type { Occurrence } from "./model";

const real = {
  fetch: globalThis.fetch,
  document: globalThis.document,
  window: globalThis.window,
};

let reads = 0;

beforeAll(() => {
  const target = { addEventListener() {}, removeEventListener() {} };
  Object.assign(globalThis, {
    fetch: (_: string, init?: RequestInit) => {
      if (init?.method === "DELETE")
        return Promise.resolve(
          Response.json({ detail: "it has more dates" }, { status: 409 }),
        );
      reads += 1;
      return Promise.resolve(Response.json({ items: [] }));
    },
    document: { ...target, visibilityState: "visible" },
    window: target,
  });
});

afterAll(() => {
  Object.assign(globalThis, real);
});

async function settle(): Promise<void> {
  for (let i = 0; i < 8; i++) {
    await new Promise((r) => setTimeout(r, 0));
    flush();
  }
}

const occurrence: Occurrence = {
  id: "e1",
  eventId: "e1",
  calendarId: "c1",
  title: "Standup",
  start: "2026-12-22T10:00:00Z",
  end: "2026-12-22T10:30:00Z",
  allDay: false,
  recurrence: "daily",
  recurring: true,
  originalStart: "2026-12-22T10:00:00Z",
  changed: false,
};

test("a refused deletion rereads the events", async () => {
  const Page = () => {
    const events = useCalendarEvents(() => ({
      start: "2026-12-01",
      end: "2026-12-31",
    }));
    createEffect(
      () => events(),
      () => {},
    );
    return null;
  };
  // `query` reads the router's context, so the page mounts under a real one.
  const Router = createRouter({
    history: memoryHistory("/"),
    routes: [{ path: "/", component: Page }],
  });
  const dispose = createRoot((end) => {
    const page = children(() =>
      createComponent(Router, { children: undefined }),
    );
    createEffect(page, () => {});
    return end;
  });
  await settle();
  expect(reads).toBe(1);

  for (const remove of [
    () => deleteEvent("e1"),
    () => deleteOccurrence(occurrence),
  ]) {
    reads = 0;
    expect(await remove().catch(() => "refused")).toBe("refused");
    await settle();
    expect(reads).toBe(1);
  }
  dispose();
});
