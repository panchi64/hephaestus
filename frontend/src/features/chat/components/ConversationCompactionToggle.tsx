import { createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Segmented, toast } from "~/ui";
import { fetchAutoCompactOverride, setAutoCompactOverride } from "../data";
import { createSettled } from "~/lib/settled";
import { StatRow } from "./StatRow";

const HINT =
  "When this conversation nears the model's context limit, fold its earlier turns into a summary and keep going. The full transcript stays here — only what the model re-reads is condensed.";

/** The three choices, keyed by a string because a radiogroup's value is one. `default`
 *  is the absence of a pin — the thread inherits the global setting. */
type Choice = "on" | "off" | "default";
const TO_OVERRIDE: Record<Choice, boolean | null> = {
  on: true,
  off: false,
  default: null,
};
const toChoice = (override: boolean | null): Choice =>
  override === null ? "default" : override ? "on" : "off";

/** The per-conversation auto-compaction control, as one row of the conversation's
 *  stats panel: the effective state as the row's value, and three choices that pin the
 *  behaviour for *this* conversation or clear the pin so it inherits the global
 *  default. The backend owns the resolution; this only reflects and relays it. Renders
 *  nothing until a thread exists.
 *
 *  It has been a `Toggle` plus a reset `Button` (in the band above the transcript), then
 *  a `Fold on` word opening a menu (in the readout line under the composer). In the panel
 *  the three choices can simply be shown: the panel is already the thing the operator
 *  opened, and a menu inside it would be a click to reach a click. "Use the default" as
 *  the third segment keeps what the menu fixed about the switch — the reset is not a
 *  second control to notice, it is one of the options. */
export function ConversationCompactionToggle(props: {
  conversationId: () => string | null;
}): JSX.Element {
  // Tag the fetched state with its conversation, so a thread switch can't show the previous
  // thread's value (or write against the wrong conversation) before the re-read lands.
  //
  // The fetcher swallows its own failure rather than rejecting, for the same reason
  // `ConversationGrants` does: this row is a secondary read in a portalled panel, which
  // sits *outside* the transcript's boundary, and a rejected read would blank the whole
  // chat screen over an unreachable toggle endpoint. Losing the row until the next thread
  // switch is the right cost.
  const read = createMemo(async () => {
    const id = props.conversationId();
    if (!id) return null;
    const s = await fetchAutoCompactOverride(id).catch(() => null);
    return s ? { id, ...s } : null;
  });
  const fetched = createSettled(read);
  // The backend's reply to the last write, shown ahead of the fetched value for its thread.
  const [saved, setSaved] = createSignal<ReturnType<typeof fetched.value>>();
  const current = () => {
    const id = props.conversationId();
    const own = saved();
    if (own && own.id === id) return own;
    const s = fetched.value();
    return s && s.id === id ? s : undefined;
  };

  // `true`/`false` pin a per-chat override; `null` clears it back to inheriting the global default.
  async function apply(next: boolean | null) {
    const id = props.conversationId();
    if (!id) return;
    try {
      const result = await setAutoCompactOverride(id, next);
      setSaved({ id, ...result });
    } catch {
      toast.error("Unable to update auto-compaction for this chat.");
    }
  }

  return (
    <Show when={current()}>
      {(s) => (
        <StatRow
          label="Auto-compaction"
          // The value says whether a pin is doing it, because "on" means two different
          // things: this thread asked for it, or it is simply what every thread does.
          value={`${s().effective ? "On" : "Off"}${s().override === null ? " (default)" : ""}`}
          hint={HINT}
        >
          <Segmented
            aria-label="Auto-compaction for this conversation"
            value={toChoice(s().override)}
            onChange={(choice) => void apply(TO_OVERRIDE[choice])}
            options={[
              { value: "on", label: "On" },
              { value: "off", label: "Off" },
              {
                value: "default",
                label: "Default",
                description: "Inherit the global setting from Settings → Chat.",
              },
            ]}
          />
        </StatRow>
      )}
    </Show>
  );
}
