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
import { dateTime, plural } from "~/lib/format";
import { ToolPolicyRow } from "./ToolPolicyRow";
import type { McpServer, McpStatus } from "../model";

const TRANSPORT_HINT =
  "STDIO runs the server as a local subprocess and talks over stdin/stdout — best for tools on this machine. HTTP connects to a server over the network at a URL — use it for remote or shared servers. SSE is the older network transport, for servers that predate Streamable HTTP.";

const TRUST_HINT =
  "An external tool's effects aren't knowable to Hephaestus, so every call pauses for your approval by default. Trust one you've vetted to let it run without asking — one tool at a time, and revocable at any moment.";

const mcpStatusFlag: Record<McpStatus, Status> = {
  connected: "nominal",
  error: "alert",
  disconnected: "idle",
};

export interface McpServerCardProps {
  server: McpServer;
  /** True while this server's connect call is in flight. */
  busy: boolean;
  onSetToolPolicy: (
    serverId: string,
    toolName: string,
    patch: { enabled?: boolean; trusted?: boolean },
  ) => void;
  onRetry: (server: McpServer) => void;
  onConfigureAuth: (server: McpServer) => void;
  onDelete: (server: McpServer) => void;
}

/** One registered server: how it is reached, whether it answered, and the tools it
 *  exposes with their two per-tool decisions. */
export function McpServerCard(props: McpServerCardProps): JSX.Element {
  const [expanded, setExpanded] = createSignal(false);
  const enabledCount = () => props.server.tools.filter((t) => t.enabled).length;
  const trustedCount = () => props.server.tools.filter((t) => t.trusted).length;
  const hasTools = () => props.server.tools.length > 0;

  const isError = () => props.server.status === "error";
  const needsAttention = () =>
    isError() || props.server.status === "disconnected";

  const errorTooltip = () => {
    const msg = props.server.errorMessage ?? "Unknown error";
    const at = props.server.errorAt
      ? ` — ${dateTime(props.server.errorAt)}`
      : "";
    return `${msg}${at}`;
  };

  return (
    <Panel
      label={props.server.name}
      state={isError() ? "alert" : "default"}
      meta={
        <Row gap={2} align="center" class="min-w-0 flex-wrap justify-end">
          <Show when={props.server.authRequired}>
            <StatusFlag status="info">Auth</StatusFlag>
          </Show>

          <Show
            when={isError()}
            fallback={
              <StatusFlag status={mcpStatusFlag[props.server.status]}>
                {props.server.status}
              </StatusFlag>
            }
          >
            <Tooltip label={errorTooltip()} side="left">
              <StatusFlag status="alert">Error</StatusFlag>
            </Tooltip>
          </Show>

          <Show when={needsAttention()}>
            <Button
              size="sm"
              variant="ghost"
              leading="refresh"
              pending={props.busy}
              onClick={() => props.onRetry(props.server)}
            >
              {props.busy ? "Connecting…" : "Retry"}
            </Button>
          </Show>

          <Show when={props.server.authRequired}>
            <Button
              size="sm"
              variant="ghost"
              leading="key"
              onClick={() => props.onConfigureAuth(props.server)}
            >
              {props.server.hasCredentials ? "Update auth" : "Configure auth"}
            </Button>
          </Show>

          <Show
            when={hasTools()}
            fallback={
              <Button
                size="sm"
                variant="ghost"
                disabled
                disabledReason="This server exposes no tools to Talos."
              >
                0 tools
              </Button>
            }
          >
            <Button
              size="sm"
              variant="ghost"
              trailing={expanded() ? "chevron-down" : "chevron-right"}
              onClick={() => setExpanded((v) => !v)}
            >
              {plural(props.server.tools.length, "tool")}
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
                onSelect: () => props.onDelete(props.server),
              },
            ]}
          />
        </Row>
      }
      flush={expanded() && hasTools()}
    >
      <Show when={!expanded()}>
        <Stack gap={2}>
          <Row gap={2} align="center">
            <Text variant="micro" tone="dim">
              Transport
            </Text>
            <Text variant="micro" tone="bright">
              {props.server.transport.toUpperCase()}
            </Text>
            <InfoHint label={TRANSPORT_HINT} size={12} />
          </Row>
          <Row gap={2} align="center">
            <Text variant="micro" tone="dim">
              Address
            </Text>
            <Text variant="micro" tone="bright" class="min-w-0 break-all">
              {props.server.url}
            </Text>
          </Row>
          <Row gap={2} align="center" class="flex-wrap">
            <Text variant="micro" tone="dim">
              Tools enabled
            </Text>
            <Text variant="micro" tone="nominal">
              {enabledCount()} / {props.server.tools.length}
            </Text>
            <Text variant="micro" tone="mark">
              ·
            </Text>
            <Text variant="micro" tone="dim">
              Trusted
            </Text>
            <Text variant="micro" tone="bright">
              {trustedCount()}
            </Text>
            <InfoHint label={TRUST_HINT} size={12} />
          </Row>

          <Show when={isError() && props.server.errorMessage}>
            <Row gap={2} align="center">
              <Text variant="micro" tone="dim">
                Last error
              </Text>
              <Text variant="micro" tone="alert" class="min-w-0 break-words">
                {props.server.errorMessage}
              </Text>
            </Row>
          </Show>
        </Stack>
      </Show>

      <Show when={expanded() && hasTools()}>
        <For each={props.server.tools} keyed={(tool) => tool.name}>
          {(tool) => (
            <ToolPolicyRow
              name={tool().name}
              icon="code"
              description={tool().description}
              enabled={tool().enabled}
              trusted={tool().trusted}
              trustHint={TRUST_HINT}
              offeredHint="Whether this tool is offered to Talos at all."
              onChange={(patch) =>
                props.onSetToolPolicy(props.server.id, tool().name, patch)
              }
            />
          )}
        </For>
        <div class="px-3 py-2">
          <Row gap={2} align="center" class="flex-wrap">
            <Text variant="micro" tone="dim">
              Transport
            </Text>
            <Text variant="micro" tone="bright">
              {props.server.transport.toUpperCase()}
            </Text>
            <InfoHint label={TRANSPORT_HINT} size={12} />
            <Text variant="micro" tone="mark">
              ·
            </Text>
            <Text variant="micro" tone="bright" class="min-w-0 break-all">
              {props.server.url}
            </Text>
          </Row>
        </div>
      </Show>
    </Panel>
  );
}
