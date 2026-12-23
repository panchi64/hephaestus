import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Row, Stack, Text } from "~/ui";
import { cautionLines, offersGrant } from "../approvalCautions";
import type { ApprovalCautions as Cautions } from "../model";
import { ConversationGrantToggle } from "./ConversationGrantToggle";

/** Why the level asked about this call, when it says. */
export function AutoReason(props: { reason: string | undefined }): JSX.Element {
  return (
    <Show when={props.reason}>
      {(reason) => (
        <Text variant="caption" tone="dim" class="break-words">
          Auto asked because {reason()}.
        </Text>
      )}
    </Show>
  );
}

/**
 * What makes this approval different from an ordinary one. The warn-accent `meta` label
 * is followed by a dim `micro` reason, since a bare word gives the operator nothing to act
 * on. Renders nothing when no caution is set.
 */
export function ApprovalCautions(props: { cautions: Cautions }): JSX.Element {
  const lines = () => cautionLines(props.cautions);
  return (
    <Stack gap={1}>
      <For each={lines()}>
        {(line) => (
          <Row gap={2} align="start">
            <Text variant="meta" tone="warn" class="shrink-0">
              {line.label}
            </Text>
            <Text variant="caption" tone="dim" class="min-w-0 break-words">
              {line.reason}
            </Text>
          </Row>
        )}
      </For>
    </Stack>
  );
}

/** The cautions, then the standing-grant opt-in unless the call is once-only. Sits above
 *  the verdict so the opt-in is set before the click that captures it. */
export function CautionsAndGrant(props: {
  cautions: Cautions;
  /** False where a standing grant is not coherent at all, as for a submitted plan. */
  grantable?: boolean;
  checked: boolean;
  disabled?: boolean;
  onChange: (allow: boolean) => void;
}): JSX.Element {
  return (
    <>
      <ApprovalCautions cautions={props.cautions} />
      <Show when={props.grantable !== false && offersGrant(props.cautions)}>
        <ConversationGrantToggle
          checked={props.checked}
          disabled={props.disabled}
          onChange={props.onChange}
        />
      </Show>
    </>
  );
}
