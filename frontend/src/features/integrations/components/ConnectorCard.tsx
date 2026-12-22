import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Icon,
  InfoHint,
  Menu,
  Panel,
  Row,
  Stack,
  StatusFlag,
  Text,
  Tooltip,
  type Status,
} from "~/ui";
import { ToolPolicyRow } from "~/features/mcp/components/ToolPolicyRow";
import { dateTime, plural } from "~/lib/format";
import type { Integration, IntegrationStatus } from "../model";

const TRUST_HINT =
  "A connector action reaches a third-party service on your behalf, so every call pauses for your approval by default. Trust one you've vetted to let it run without asking — one action at a time, and revocable at any moment.";

const intStatusFlag: Record<IntegrationStatus, Status> = {
  ok: "nominal",
  untested: "idle",
  error: "alert",
};

/** One configured connector: its last test, and its actions with their two decisions. */
export function ConnectorCard(props: {
  integration: Integration;
  busy: boolean;
  onSetActionPolicy: (
    integrationId: string,
    actionName: string,
    patch: { enabled?: boolean; trusted?: boolean },
  ) => void;
  onTest: (integration: Integration) => void;
  onConfigure: (integration: Integration) => void;
  onDelete: (integration: Integration) => void;
}): JSX.Element {
  const [expanded, setExpanded] = createSignal(false);
  const actions = () => props.integration.actions;
  const trustedCount = () => actions().filter((a) => a.trusted).length;

  return (
    <Panel
      label={props.integration.name}
      state={props.integration.status === "error" ? "alert" : "default"}
      meta={
        <Row gap={2} align="center" class="min-w-0 flex-wrap justify-end">
          <Text variant="micro" tone="dim">
            {props.integration.type}
          </Text>
          <StatusFlag
            status={props.integration.configured ? "nominal" : "idle"}
          >
            {props.integration.configured ? "Configured" : "Not set up"}
          </StatusFlag>
          <Show
            when={props.integration.status === "error"}
            fallback={
              <StatusFlag status={intStatusFlag[props.integration.status]}>
                {props.integration.status}
              </StatusFlag>
            }
          >
            <Tooltip
              label={props.integration.errorMessage ?? "Unknown error"}
              side="left"
            >
              <StatusFlag status="alert">Error</StatusFlag>
            </Tooltip>
          </Show>

          <Button
            size="sm"
            variant="ghost"
            leading="activity"
            pending={props.busy}
            onClick={() => props.onTest(props.integration)}
          >
            {props.busy ? "Testing…" : "Test"}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            leading="settings"
            onClick={() => props.onConfigure(props.integration)}
          >
            Configure
          </Button>
          <Show when={actions().length}>
            <Button
              size="sm"
              variant="ghost"
              trailing={expanded() ? "chevron-down" : "chevron-right"}
              onClick={() => setExpanded((v) => !v)}
            >
              {plural(actions().length, "action")}
            </Button>
          </Show>

          <Menu
            trigger={
              <span class="px-1 text-dim hover:text-bright">
                <Icon name="more" size={14} />
              </span>
            }
            items={[
              {
                label: "Delete",
                icon: "trash",
                danger: true,
                onSelect: () => props.onDelete(props.integration),
              },
            ]}
          />
        </Row>
      }
      flush={expanded() && actions().length > 0}
    >
      <Show when={!expanded()}>
        <Stack gap={2}>
          <Row gap={2} align="center">
            <Text variant="micro" tone="dim">
              Base URL
            </Text>
            <Text variant="micro" tone="bright" class="min-w-0 break-all">
              {props.integration.baseUrl}
            </Text>
          </Row>
          <Row gap={2} align="center">
            <Text variant="micro" tone="dim">
              Actions trusted
            </Text>
            <Text variant="micro" tone="nominal">
              {trustedCount()} / {actions().length}
            </Text>
            <InfoHint label={TRUST_HINT} size={12} />
          </Row>
          <Show when={props.integration.lastTestedAt}>
            {(at) => (
              <Row gap={2} align="center">
                <Text variant="micro" tone="dim">
                  Last tested
                </Text>
                <Text variant="micro" tone="bright">
                  {dateTime(at())}
                </Text>
              </Row>
            )}
          </Show>
          <Show when={props.integration.errorMessage}>
            <Row gap={2} align="center">
              <Text variant="micro" tone="dim">
                Last error
              </Text>
              <Text variant="micro" tone="alert" class="min-w-0 break-words">
                {props.integration.errorMessage}
              </Text>
            </Row>
          </Show>
        </Stack>
      </Show>

      <Show when={expanded() && actions().length}>
        <For each={actions()} keyed={(action) => action.name}>
          {(action) => (
            <ToolPolicyRow
              name={action().name}
              icon="link"
              method={action().method}
              description={action().description}
              enabled={action().enabled}
              trusted={action().trusted}
              trustHint={TRUST_HINT}
              offeredHint="Whether this action is offered to Talos at all."
              onChange={(patch) =>
                props.onSetActionPolicy(
                  props.integration.id,
                  action().name,
                  patch,
                )
              }
            />
          )}
        </For>
      </Show>
    </Panel>
  );
}
