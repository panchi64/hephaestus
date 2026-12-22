import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Chip, Combobox, Panel, Row, Stack, Text } from "~/ui";
import { contextWindow } from "~/lib/format";
import type { ModelEndpoint } from "~/lib/stores/models";
import { EndpointHealthFlag } from "./EndpointHealthFlag";

/** One job, one model: a picker whose choice implies the endpoint, and the facts the
 *  backend reports about that endpoint. */
export interface ModelRoleCardProps {
  /** The job's name, such as "Chat model". */
  label: string;
  /** One sentence saying what this model actually does for the operator. */
  description: string;
  /** Grouped picker options, one group per endpoint (plus any caller-local
   *  option, e.g. "Same as chat model"). */
  groups: { label: string; options: { value: string; label: string }[] }[];
  value: string;
  onChange: (value: string) => void;
  /** Fired when the picker opens — the caller re-asks its endpoints what they serve,
   *  so a model that appeared since the page loaded is in the list being looked at. */
  onOpen?: () => void;
  /** Trigger text when nothing is chosen. */
  placeholder: string;
  /** The endpoint backing the current choice — the source of the facts row. */
  endpoint?: ModelEndpoint;
  /** True when the shown model is the backend's default rather than the operator's
   *  choice — `main` with nothing bound resolves to the first usable endpoint/model.
   *  The picker shows it either way (it is what a turn runs on), but *this* card
   *  describes the configuration, so it has to distinguish the two: a default moves
   *  when a better endpoint appears, and a pin does not. */
  implicit?: boolean;
  /** The window the binding runs under. The endpoint's own column is only the
   *  operator's override, so a server reporting its window would otherwise show none. */
  contextWindow?: number | null;
  /** A sentence saying why this pick can't be used yet (the send gate's reason). */
  warning?: string;
  /** Extra controls belonging to this job (e.g. the re-embed readout). */
  children?: JSX.Element;
}

export function ModelRoleCard(props: ModelRoleCardProps): JSX.Element {
  return (
    <Panel label={props.label}>
      <Stack gap={3}>
        <Text variant="caption" tone="dim">
          {props.description}
        </Text>

        <Combobox
          groups={props.groups}
          value={props.value}
          onChange={props.onChange}
          onOpen={props.onOpen}
          leading="cpu"
          placeholder={props.placeholder}
          searchPlaceholder="Search models…"
          emptyHint="No models. Add an endpoint on the Endpoints tab."
          aria-label={props.label}
        />

        <Show when={props.endpoint}>
          {(ep) => (
            <Row gap={2} align="center" class="flex-wrap">
              <Text variant="micro" tone="dim">
                {ep().name}
              </Text>
              <EndpointHealthFlag status={ep().lastStatus} />
              <Show when={props.implicit}>
                <Text variant="micro" tone="dim">
                  · defaulting to this
                </Text>
              </Show>
              <Show when={props.contextWindow ?? ep().contextWindow}>
                {(cw) => <Chip>CTX {contextWindow(cw())}</Chip>}
              </Show>
              <Show when={ep().nativeTools}>
                <Chip>Tools</Chip>
              </Show>
              <Show when={ep().vision}>
                <Chip>Vision</Chip>
              </Show>
            </Row>
          )}
        </Show>

        <Show when={props.warning}>
          {(w) => (
            <Text variant="micro" tone="alert">
              {w()}
            </Text>
          )}
        </Show>

        {props.children}
      </Stack>
    </Panel>
  );
}
