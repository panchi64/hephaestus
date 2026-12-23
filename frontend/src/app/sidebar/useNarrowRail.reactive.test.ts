import { afterAll, beforeAll, expect, test } from "bun:test";
import { createRouter, memoryHistory } from "@solidjs/router";
import {
  children,
  createComponent,
  createEffect,
  createRoot,
  flush,
} from "solid-js";
import { isOverlayOpen } from "~/ui";
import {
  railCollapsed,
  railOverPage,
  setRailCollapsed,
  toggleRailCollapsed,
} from "./railShape";
import { useNarrowRail } from "./useNarrowRail";

/* The preload fails a test that disposes the rail with a write in an owned scope. */

const real = {
  document: globalThis.document,
  window: globalThis.window,
  HTMLElement: globalThis.HTMLElement,
};
let narrow = true;
const onResize = new Set<() => void>();

beforeAll(() => {
  const target = { addEventListener() {}, removeEventListener() {} };
  Object.assign(globalThis, {
    HTMLElement: class {},
    document: { ...target, activeElement: null },
    window: {
      ...target,
      matchMedia: () => ({
        get matches() {
          return narrow;
        },
        addEventListener: (_: string, run: () => void) => onResize.add(run),
        removeEventListener: (_: string, run: () => void) =>
          onResize.delete(run),
      }),
    },
  });
});
afterAll(() => {
  Object.assign(globalThis, real);
});

async function settle(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise((r) => setTimeout(r, 0));
    flush();
  }
}

async function resize(to: "narrow" | "wide"): Promise<void> {
  narrow = to === "narrow";
  for (const run of onResize) run();
  await settle();
}

async function mount(): Promise<() => Promise<void>> {
  const Router = createRouter({
    history: memoryHistory("/"),
    routes: [
      {
        path: "/",
        component: () => {
          useNarrowRail(() => undefined);
          return null;
        },
      },
    ],
  });
  const dispose = createRoot((end) => {
    const page = children(() =>
      createComponent(Router, { children: undefined }),
    );
    createEffect(page, () => {});
    return end;
  });
  await settle();
  return async () => {
    dispose();
    await settle();
  };
}

const toggle = async (): Promise<void> => {
  toggleRailCollapsed();
  await settle();
};

for (const open of [false, true])
  test(`signing out with the rail ${open ? "open" : "closed"} leaves nothing behind`, async () => {
    narrow = true;
    const unmount = await mount();
    if (open) await toggle();
    expect(isOverlayOpen()).toBe(open);
    await unmount();
    expect(isOverlayOpen()).toBe(false);

    const again = await mount();
    expect(railOverPage()).toBe(false);
    expect(isOverlayOpen()).toBe(false);
    await again();
  });

test("the rail is an overlay only while it lies over a narrow page", async () => {
  narrow = false;
  setRailCollapsed(false);
  const unmount = await mount();
  expect(railCollapsed()).toBe(false);
  expect(isOverlayOpen()).toBe(false);

  await resize("narrow");
  await toggle();
  expect(isOverlayOpen()).toBe(true);

  await resize("wide");
  expect(isOverlayOpen()).toBe(false);
  expect(railCollapsed()).toBe(false);
  await unmount();
});
