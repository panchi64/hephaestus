import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Text } from "~/ui";
import { useAgentName } from "../agentDirectory";
import type { WorkStep } from "../workShape";
import { Branch, type BranchEdge } from "./Branch";
import { ProcessRow, Sep } from "./ProcessRow";

/** The shut work log's latest step, hung off the header by an elbow: the header says why
 *  the run is working, this row what it last did.
 *
 *  `trace` is the caller's: only a step that arrives straight into the fold traces in. */
export function WorkLogLatest(props: {
  step: WorkStep;
  edge: BranchEdge;
  trace?: boolean;
}): JSX.Element {
  const agentName = useAgentName();
  const named = () => agentName(props.step.agent);
  return (
    <Branch edge={props.edge} trace={props.trace}>
      <ProcessRow
        open={false}
        foldable={false}
        onToggle={() => {}}
        icon={props.step.icon}
        label={props.step.label}
      >
        <Show when={named() ?? props.step.detail}>
          {(detail) => (
            <>
              <Sep />
              <Text
                variant="micro"
                tone={named() ? "bright" : "dim"}
                class="min-w-0 truncate"
              >
                {detail()}
              </Text>
            </>
          )}
        </Show>
        <Show when={props.step.failed}>
          <Sep />
          <Text variant="meta" tone="alert" class="shrink-0">
            Failed
          </Text>
        </Show>
      </ProcessRow>
    </Branch>
  );
}
