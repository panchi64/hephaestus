/** A component releasing its claim, explicitly or by being disposed, must not disturb anyone
 *  else's. Claims are module-level, so each test disposes the roots it opens. */

import { afterEach, describe, expect, test } from "bun:test";
import { createRoot } from "solid-js";
import {
  activeDownload,
  createDownloadSlot,
  type ActiveDownload,
  type DownloadSlot,
} from "./downloadRegistry";
import type { SurfaceId } from "./surfaces";

const file = (name: string): ActiveDownload => ({
  name,
  getBlob: async () => new Blob([name]),
});

const open = new Set<() => void>();

/** A component that owns a download slot, with the handle to dispose it. */
function mount(surface: SurfaceId = "view"): {
  arm: DownloadSlot;
  dispose: () => void;
} {
  return createRoot((dispose) => {
    open.add(dispose);
    return {
      arm: createDownloadSlot(surface),
      dispose: () => {
        open.delete(dispose);
        dispose();
      },
    };
  });
}

/** Disposal releases a claim on the next microtask. */
const settle = (): Promise<void> => Promise.resolve();

afterEach(async () => {
  for (const dispose of [...open]) dispose();
  open.clear();
  await settle();
});

describe("download claims", () => {
  test("nothing is armed until someone arms it", () => {
    expect(activeDownload("view")).toBeNull();
    const a = mount();
    expect(activeDownload("view")).toBeNull();
    a.arm(file("one"));
    expect(activeDownload("view")?.name).toBe("one");
  });

  test("the most recently armed claim is the one on offer", () => {
    const a = mount();
    const b = mount();
    a.arm(file("a"));
    b.arm(file("b"));
    expect(activeDownload("view")?.name).toBe("b");
    // Re-arming moves a claim to the front, rather than leaving it where it first
    // landed — the control follows the view that most recently got bytes in hand.
    a.arm(file("a2"));
    expect(activeDownload("view")?.name).toBe("a2");
  });

  test("a view offers its own file, whatever another one armed since", () => {
    mount("view").arm(file("report.html"));
    mount("files").arm(file("a.ts"));
    expect(activeDownload("view")?.name).toBe("report.html");
    expect(activeDownload("files")?.name).toBe("a.ts");
    expect(activeDownload("plan")).toBeNull();
  });

  test("disposing an owner releases only its own claim", async () => {
    const a = mount();
    const b = mount();
    a.arm(file("a"));
    b.arm(file("b"));

    b.dispose();
    await settle();
    expect(activeDownload("view")?.name).toBe("a");

    a.dispose();
    await settle();
    expect(activeDownload("view")).toBeNull();
  });

  test("disposing the owner that is NOT on offer leaves the offer standing", async () => {
    const a = mount();
    const b = mount();
    a.arm(file("a"));
    b.arm(file("b"));

    a.dispose();
    await settle();
    expect(activeDownload("view")?.name).toBe("b");
  });

  test("standing down clears only the caller, and can be re-armed", () => {
    const a = mount();
    const b = mount();
    a.arm(file("a"));
    b.arm(file("b"));

    b.arm(null);
    expect(activeDownload("view")?.name).toBe("a");

    b.arm(file("b2"));
    expect(activeDownload("view")?.name).toBe("b2");
  });

  test("standing down twice is harmless", () => {
    const a = mount();
    a.arm(file("a"));
    a.arm(null);
    a.arm(null);
    expect(activeDownload("view")).toBeNull();
  });
});
