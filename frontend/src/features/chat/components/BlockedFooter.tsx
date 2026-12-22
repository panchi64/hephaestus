import { Show, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useSettingsRoute } from "~/app/settings-dialog/useSettingsRoute";
import { CONTEXT_OVERFLOW_DETAIL } from "~/lib/stream";
import { Button, Disclosure, Icon, Text } from "~/ui";
import { stopMarker, storedFailure } from "../data/stopMarker";
import { plainFailure, turnFailure, UNKNOWN_FAILURE } from "../runFailure";

export interface BlockedFooterProps {
  messageId: string;
  /** The turn's `blocked_reason`. */
  detail: string | undefined;
  onContinue?: () => void;
  onCompactAndRetry?: () => void;
  compacting?: boolean;
}

function OpenModels(): JSX.Element {
  const settings = useSettingsRoute();
  return (
    <Button
      variant="ghost"
      size="sm"
      leading="settings"
      onClick={() => settings.show("models")}
    >
      Open Settings → Models
    </Button>
  );
}

/** Why a turn stopped and what can be done about it, on whichever message carries the turn's
 *  `blocked_reason`. A request refused as too long, matched on the backend's exact detail
 *  string, also offers Compact and retry. */
export function BlockedFooter(props: BlockedFooterProps): JSX.Element {
  const overflowed = () => props.detail === CONTEXT_OVERFLOW_DETAIL;
  const marker = () => stopMarker(props.detail);
  const failure = createMemo(() => turnFailure(props.messageId, props.detail));
  /** The endpoint's own text, or what is left of it once the page has been reloaded. */
  const details = () => {
    const failed = failure();
    if (!failed || failed.message) return failed?.message;
    const named = [failed.kind, failed.status].filter(Boolean).join(" ");
    return `${named}. The error's own text isn't kept after a reload.`;
  };
  const plain = createMemo(() => {
    const failed = failure();
    return failed && (plainFailure(failed) ?? UNKNOWN_FAILURE);
  });
  const text = () => {
    const known = plain();
    if (!known) return marker().text;
    const said = `${known.said} ${known.next}`;
    // The turn on screen is an earlier answer, so the marker says that first.
    return storedFailure(props.detail)?.redo
      ? `${marker().text} ${said}`
      : said;
  };
  return (
    <div class="flex flex-col gap-1">
      <div class="flex flex-wrap items-center gap-2 text-warn">
        <Show when={!marker().byOperator}>
          <Icon name="warning" size={12} class="shrink-0" />
        </Show>
        <Text
          variant="micro"
          tone={marker().byOperator ? "dim" : "warn"}
          class="min-w-0 break-words"
        >
          {text()}
        </Text>
        <Show when={overflowed() && props.onCompactAndRetry}>
          {/* Must show pending: a second press skips compacting and resends the request. */}
          <Button
            variant="ghost"
            size="sm"
            leading="layers"
            pending={props.compacting}
            onClick={() => props.onCompactAndRetry?.()}
          >
            Compact and retry
          </Button>
        </Show>
        <Show when={plain()?.inModels}>
          <OpenModels />
        </Show>
        <Show when={marker().resumable && props.onContinue}>
          <Button
            variant="ghost"
            size="sm"
            leading="play"
            onClick={() => props.onContinue?.()}
          >
            Continue
          </Button>
        </Show>
      </div>
      <Show when={details()}>
        {(message) => (
          <Disclosure label="Details">
            <Text
              as="div"
              variant="code"
              tone="dim"
              class="scrollbar-thin max-h-40 overflow-y-auto text-left break-words whitespace-pre-wrap"
            >
              {message()}
            </Text>
          </Disclosure>
        )}
      </Show>
    </div>
  );
}
