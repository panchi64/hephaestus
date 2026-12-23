import { createSignal } from "solid-js";

const [threadListChanges, setThreadListChanges] = createSignal(0);

/** Counts the times the backend has said the thread list may have changed. */
export { threadListChanges };

export function noteThreadListChange(): void {
  setThreadListChanges((n) => n + 1);
}
