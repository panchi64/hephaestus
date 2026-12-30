import { expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { toast } from "~/ui";
import { toastMessages } from "~/ui/components/Toast";
import { applyStatus, markLocked } from "./store";
import { useToastLock } from "./useToastLock";

test("a lock takes away every toast but those that can't be about a private thread", () => {
  applyStatus({
    pin_set: true,
    unlocked: true,
    relock_at: null,
    relock_minutes: 15,
  });
  const [signedIn, setSignedIn] = createSignal(true);
  const end = createRoot((dispose) => {
    useToastLock(signedIn);
    return dispose;
  });
  // Other files' tests leave toasts behind.
  toast.clear();
  flush();
  const action = { label: "Undo", onClick: () => {} };
  toast.error("Couldn't put diary.md back", { duration: 0 });
  toast.success("Archived Roof", {
    duration: 0,
    action: { ...action, outlivesLock: true },
  });
  toast.success("Forked into a new thread", {
    duration: 0,
    action: { ...action, outlivesLock: false },
  });
  toast.warn("Close some windows", { duration: 0, outlivesLock: true });
  flush();
  expect(toastMessages()).toHaveLength(4);

  markLocked();
  flush();
  expect(toastMessages()).toEqual(["Archived Roof", "Close some windows"]);

  // Signing out leaves nothing over the sign-in screen.
  setSignedIn(false);
  flush();
  expect(toastMessages()).toEqual([]);
  end();
});
