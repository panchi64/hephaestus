import { createEffect, createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { api } from "~/lib/api";
import { apiUrl } from "~/lib/config";
import { clockTimeSeconds } from "~/lib/format";
import { usePoll } from "~/lib/usePoll";
import { EmptyState, Text } from "~/ui";
import type { ViewLiveRef } from "../model";
import { SandboxedFrame } from "./SandboxedFrame";

/** Well under the sandbox's idle window, so a foregrounded tab notices a reap. */
const STATUS_POLL_MS = 5_000;

/** The `token` segment of a live head's proxied URL (`/previews/{token}/…`) — the
 *  one thing `/views/live/status` needs to ask whether it's still running. */
function tokenFromUrl(url: string): string | null {
  const match = /^\/previews\/([^/]+)\//.exec(url);
  return match ? match[1] : null;
}

/** The URL token is the credential. Sandboxed without `allow-same-origin`, so the generated app
 *  can't act as the operator. Polled because the idle reaper kills the server with no event. */
export function ViewLiveContent(props: {
  live: ViewLiveRef;
  /** Manual reload nonce — bumping it reloads the running server's page in place. */
  reloadKey: number;
  /** Operator zoom step (-2..+2), applied as whole-page scale on the frame. */
  fontStep?: number;
}): JSX.Element {
  const [stopped, setStopped] = createSignal(false);
  const [unreachable, setUnreachable] = createSignal<string | null>(null);
  // An unrecognized URL shape has no token: nothing to poll, just render it.
  const token = createMemo(() => tokenFromUrl(props.live.url));

  // A verdict or a reply for a token the head has since moved off is dropped.
  const check = async (asked: string | null): Promise<void> => {
    if (!asked) return;
    try {
      const res = await api.get<{ status: string }>(
        `/views/live/status?token=${encodeURIComponent(asked)}`,
      );
      if (asked !== token()) return;
      setUnreachable(null);
      if (res.status !== "running") setStopped(true);
    } catch {
      // A failed request isn't a "stopped" verdict, so the iframe stays up.
      if (asked === token()) setUnreachable(clockTimeSeconds(new Date()));
    }
  };

  createEffect(token, (asked) => {
    setStopped(false);
    setUnreachable(null);
    void check(asked);
  });

  usePoll(
    () => {
      if (!stopped()) void check(token());
    },
    STATUS_POLL_MS,
    {
      while: () => token() !== null && !stopped(),
      visibleOnly: true,
      onFocus: true,
    },
  );

  return (
    <Show
      when={!stopped()}
      fallback={
        <EmptyState
          icon="warning"
          message="Live preview stopped"
          hint="Its server shut down after sitting idle. Ask Talos to serve it again."
        />
      }
    >
      <div class="flex h-full min-h-0 flex-col">
        <Show when={unreachable()}>
          {(t) => (
            <div class="shrink-0 px-2 py-1">
              <Text variant="caption" tone="dim">
                Couldn't reach the live preview. Last checked {t()}
              </Text>
            </div>
          )}
        </Show>
        <div class="min-h-0 flex-1">
          <SandboxedFrame
            src={apiUrl(props.live.url)}
            title={props.live.title ?? "Live view"}
            reloadKey={props.reloadKey}
            fontStep={props.fontStep}
          />
        </div>
      </div>
    </Show>
  );
}
