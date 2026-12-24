import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Collapse, Text, copyToClipboard, Icon, REVEAL_BASE } from "~/ui";
import { compactCount } from "~/lib/format";
import { INJECTION_ICON, segmentLabel } from "../contextLabels";
import type { ContextInjection } from "../model";
import { ProcessRow, Sep, createAdoptedOpen } from "./ProcessRow";

/** Placement sets the cost: churn at the head invalidates the whole prompt-prefix cache, the
 *  tail leaves it stable, and a summary block is replayed until the next fold. */
const PLACEMENT: Record<ContextInjection["placement"], string> = {
  instructions: "at the prompt head",
  prompt: "at the turn's tail",
  summary: "on the compaction summary",
};

/** Context the chassis added, dashed so it never reads as something the model did. Its token
 *  figure is estimated the same way as the context gauge's, so the two agree. */
export function ContextInjectionCard(props: {
  injection: ContextInjection;
  open?: boolean;
}): JSX.Element {
  const { open, toggle } = createAdoptedOpen(props);
  const copyText = (e: MouseEvent): void => {
    e.stopPropagation();
    copyToClipboard(props.injection.text, "Injected context");
  };
  return (
    <div class="group/context">
      {/* No `hover:bg-raised`: that fill is for the model's calls. */}
      <ProcessRow
        open={open()}
        onToggle={toggle}
        icon={INJECTION_ICON}
        frame="diamond"
        dashed
        label={segmentLabel(props.injection.contributor)}
        title={`Context injected by ${props.injection.contributor}`}
        trailing={
          <>
            <Text variant="micro" tone="dim" class="tabular-nums">
              ~{compactCount(props.injection.tokens, true)}
            </Text>
            <button
              type="button"
              aria-label="Copy injected context"
              onClick={copyText}
              class={`${REVEAL_BASE} text-dim hover:text-bright group-hover/context:opacity-100`}
            >
              <Icon name="copy" size={12} />
            </button>
          </>
        }
      >
        {/* Says in words what the glyph and dashes say visually (design §12). */}
        <Sep />
        <Text variant="micro" tone="dim" class="min-w-0 shrink-0">
          Injected
        </Text>
        <Sep />
        <Text variant="micro" tone="dim" class="min-w-0 truncate">
          {PLACEMENT[props.injection.placement]}
        </Text>
      </ProcessRow>
      <Collapse open={open()}>
        <div class="flex flex-col gap-1 px-2 py-1.5">
          <Text
            variant="micro"
            tone="dim"
            class="max-h-64 overflow-y-auto whitespace-pre-wrap break-words"
          >
            {props.injection.text}
          </Text>
          <Show when={props.injection.truncated}>
            <Text variant="caption" tone="dim">
              Shown to here; the model was given the whole block.
            </Text>
          </Show>
        </div>
      </Collapse>
    </div>
  );
}
