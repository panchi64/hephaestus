import { afterAll, beforeAll, expect, test } from "bun:test";
import { createRouter, memoryHistory } from "@solidjs/router";
import {
  children,
  createComponent,
  createEffect,
  createRoot,
  flush,
} from "solid-js";
import { useOverview } from "~/features/dashboard/data";
import { applyStatus } from "~/features/private/store";
import { useScheduledTasks, useTaskRuns } from "./data";

const real = {
  fetch: globalThis.fetch,
  document: globalThis.document,
  window: globalThis.window,
};

let asked: string[] = [];

beforeAll(() => {
  const target = { addEventListener() {}, removeEventListener() {} };
  Object.assign(globalThis, {
    fetch: (url: string) => {
      const path = new URL(String(url)).pathname;
      asked.push(path);
      return Promise.resolve(
        Response.json(
          path === "/overview" ? { capabilities: [] } : { items: [] },
        ),
      );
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

function setArea(unlocked: boolean): void {
  applyStatus({
    pin_set: true,
    unlocked,
    relock_at: null,
    relock_minutes: 15,
  });
  flush();
}

test("a lock or unlock reads tasks, their runs and the overview again", async () => {
  setArea(true);
  const Page = () => {
    const reads = [useScheduledTasks(), useTaskRuns(() => "t1"), useOverview()];
    for (const read of reads)
      createEffect(
        () => read(),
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
  const all = ["/overview", "/tasks", "/tasks/t1/runs"];
  expect(asked.toSorted()).toEqual(all);

  for (const open of [false, true]) {
    asked = [];
    setArea(open);
    await settle();
    expect([open, asked.toSorted()]).toEqual([open, all]);
  }
  dispose();
});
