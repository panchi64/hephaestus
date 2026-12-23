import { onCleanup } from "solid-js";

/** What of a `createChatStream` says whether a run is in flight, and picks it up. */
interface ResumableStream {
  activeRunId: () => string | null;
  sending: () => boolean;
  messages: readonly { streaming?: boolean }[];
  lastSeq: () => number;
  reattachRun: (runId: string, opts: { fromSeq: number }) => Promise<void>;
}

/** Reattach to the run in flight from the last event shown. No-op without one. */
export function resumeRun(stream: ResumableStream): void {
  const runId = stream.activeRunId();
  const inFlight = stream.sending() || stream.messages.some((m) => m.streaming);
  if (runId && inFlight)
    void stream.reattachRun(runId, { fromSeq: stream.lastSeq() });
}

/** Resume the run when the page is shown again, as a hidden tab throttles the reader until it
 *  stalls, and when the network is back. Call inside a reactive root. */
export function resumeOnReturn(stream: ResumableStream): void {
  const resume = (): void => resumeRun(stream);
  const onVisible = (): void => {
    if (document.visibilityState === "visible") resume();
  };
  document.addEventListener("visibilitychange", onVisible);
  window.addEventListener("online", resume);
  onCleanup(() => {
    document.removeEventListener("visibilitychange", onVisible);
    window.removeEventListener("online", resume);
  });
}
