import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Disclosure, Panel, Text, WorkPattern } from "~/ui";
import { compactCount } from "~/lib/format";
import type { SummarySection } from "~/lib/stream";
import { asCompactionReason, compactionReasonCause } from "../compactionReason";
import type { ChatMessage } from "../model";
import { CompactionRow as Row } from "./CompactionRow";
import { CompactionSummary } from "./CompactionSummary";

/** Mono, prose included, so the chassis' record doesn't read as part of the conversation. On
 *  `conversation.compacted` the settled turn is seated at the fold boundary and scrolled to. */
export function CompactionTurn(props: { message: ChatMessage }): JSX.Element {
  const m = () => props.message;
  const live = () => m().compaction;
  return (
    <div class="my-2 w-full">
      <Show when={live()} fallback={<Settled message={props.message} />}>
        {(c) => (
          <Panel
            dense
            flush
            label="Compacting context"
            meta={<WorkPattern kind="compact" class="text-info" />}
          >
            <div class="divide-line divide-y">
              <Row legend="Compacting">
                <Text variant="code" tone="dim">
                  {c().messages} {c().messages === 1 ? "message" : "messages"}
                  <Show when={c().tokensEstimate > 0}>
                    {" · ~"}
                    {compactCount(c().tokensEstimate, true)} tokens
                  </Show>
                  {" · "}
                  {compactionReasonCause(c().reason)}
                </Text>
              </Row>
              {/* Raw model output, not the checkpoint. Height is bounded so the stream
                  can't push the composer off screen. */}
              <Show when={c().summary}>
                <Row legend="Writing">
                  <Text
                    variant="code"
                    tone="dim"
                    class="block max-h-40 overflow-hidden break-words whitespace-pre-wrap"
                  >
                    {c().summary}
                  </Text>
                </Row>
              </Show>
            </div>
          </Panel>
        )}
      </Show>
    </div>
  );
}

function Settled(props: { message: ChatMessage }): JSX.Element {
  const m = () => props.message;
  const before = () => m().tokensBefore ?? 0;
  const after = () => m().tokensAfter ?? 0;
  const freed = () => Math.max(0, before() - after());
  const folded = () => m().foldedMessages ?? 0;
  const sections = (): SummarySection[] =>
    m().summarySections?.length
      ? (m().summarySections ?? [])
      : [{ key: "", body: m().content, untrusted: false, voice: "prose" }];
  const kept = () =>
    [
      ...sections().map((section) => section.key || "Briefing"),
      ...((m().restored?.length ?? 0) > 0 ? ["Restored"] : []),
    ].join(" · ");
  return (
    <Panel
      dense
      flush
      label="Context compacted"
      meta={
        <Text variant="meta" tone="dim" class="tabular-nums">
          {/* Typed in sentence case; `meta` is what sets it in capitals. */}
          <Show when={freed() > 0} fallback={<>No room freed</>}>
            Freed ~{compactCount(freed(), true)}
          </Show>
        </Text>
      }
    >
      <Disclosure
        label="Summary"
        triggerClass="w-full px-2 py-1.5"
        labelNode={
          <Text variant="code" tone="dim" class="min-w-0 truncate">
            <Show when={folded() > 0}>
              {folded()} {folded() === 1 ? "message" : "messages"}
              {" · "}
            </Show>
            {compactionReasonCause(
              asCompactionReason(m().compactionReason) ?? "threshold",
            )}
            {" — "}
            {kept()}
          </Text>
        }
        class="divide-line divide-y border-t border-line"
      >
        {/* Zero for both means nothing to report. Pass `undefined`, not a `Show`: any
            element is truthy and would draw an empty readout slot. */}
        <Row
          legend="Summary"
          readout={
            before() > 0 || after() > 0 ? (
              <>
                ~{compactCount(after(), true)} · WAS ~
                {compactCount(before(), true)}
              </>
            ) : undefined
          }
        >
          {/* Nothing else on screen says the dimmed turns are kept, only no longer read. */}
          <Text variant="caption" tone="dim">
            Dimmed turns above are no longer sent to the model. This summary
            stands in for them, and the thread keeps every one.
          </Text>
        </Row>
        {/* The backend's parse of the checkpoint. One with none, or whose text drifted from
            the format, shows as a single keyless section. */}
        <CompactionSummary
          sections={sections()}
          restored={m().restored ?? []}
        />
      </Disclosure>
    </Panel>
  );
}
