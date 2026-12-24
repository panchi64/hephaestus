import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, SettingRow, StatusFlag, Text, Toggle } from "~/ui";
import type { EndpointDiscovery, ModelEndpoint } from "~/lib/stores/models";
import { EndpointDiscoveryFlag } from "./EndpointDiscoveryFlag";
import { EndpointHealthFlag } from "./EndpointHealthFlag";

/** One endpoint: what it is, what state it's in, and what can be done to it.
 *  Presentational — every action is the caller's. */
export function EndpointRow(props: {
  endpoint: ModelEndpoint;
  /** Resolved provider display name; falls back to the raw id upstream. */
  providerName: string;
  discovery?: EndpointDiscovery;
  testing: boolean;
  onToggleEnabled: () => void;
  onTest: () => void;
  onEdit: () => void;
  onDelete: () => void;
}): JSX.Element {
  const ep = () => props.endpoint;
  const summary = () =>
    [props.providerName, ep().model, ep().baseUrl].filter(Boolean).join(" · ");

  return (
    <SettingRow
      label={ep().name}
      description={
        <Text variant="micro" tone="dim" class="break-all">
          {summary()}
        </Text>
      }
      status={
        <>
          <EndpointHealthFlag status={ep().lastStatus} />
          <Show when={props.discovery}>
            {(d) => <EndpointDiscoveryFlag discovery={d()} />}
          </Show>
          <Show when={!ep().enabled}>
            <StatusFlag>Disabled</StatusFlag>
          </Show>
          <Show when={ep().hasApiKey}>
            <StatusFlag>Key set</StatusFlag>
          </Show>
          <Show when={ep().vision}>
            <StatusFlag>Vision</StatusFlag>
          </Show>
          <Show when={ep().thinking}>
            <StatusFlag>Thinking</StatusFlag>
          </Show>
        </>
      }
      below={
        <Show when={ep().lastStatus === "error" && ep().lastErrorDetail}>
          <Text variant="caption" tone="alert" as="p" class="mt-2 break-words">
            {ep().lastErrorDetail}
          </Text>
        </Show>
      }
    >
      <Button
        variant="ghost"
        size="sm"
        leading="refresh"
        disabled={props.testing}
        onClick={props.onTest}
      >
        {props.testing ? "Testing…" : "Test"}
      </Button>
      <Button variant="ghost" size="sm" leading="edit" onClick={props.onEdit}>
        Edit
      </Button>
      <Button
        variant="ghost"
        size="sm"
        leading="trash"
        onClick={props.onDelete}
      >
        Delete
      </Button>
      <Toggle
        aria-label={ep().name}
        checked={ep().enabled}
        onChange={props.onToggleEnabled}
      />
    </SettingRow>
  );
}
