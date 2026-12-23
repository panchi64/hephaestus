import { expect, test } from "bun:test";
import { createMemo, createRoot, createSignal, flush } from "solid-js";
import {
  activeDownload,
  createDownloadSlot,
  type DownloadSlot,
} from "./downloadRegistry";

// Regression: a `Switch` branch change disposes the view from inside the parent's
// computation, so the release write runs in an owned scope.
test("a claim torn down by a re-running parent releases cleanly", async () => {
  const [shown, setShown] = createSignal(true);
  let arm: DownloadSlot | undefined;
  const dispose = createRoot((dispose) => {
    const branch = createMemo(() => {
      if (shown()) arm = createDownloadSlot("view");
      return shown();
    });
    branch();
    return dispose;
  });
  flush();
  arm?.({ name: "branch", getBlob: async () => new Blob(["branch"]) });
  flush();
  expect(activeDownload("view")?.name).toBe("branch");

  setShown(false);
  flush();
  await Promise.resolve();
  flush();
  expect(activeDownload("view")).toBeNull();
  dispose();
});
