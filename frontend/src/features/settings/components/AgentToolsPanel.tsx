import { createMemo, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import {
  CodeSpanText,
  Disclosure,
  EmptyState,
  errorText,
  Resource,
  Row,
  Stack,
  StatusFlag,
  Text,
  Toggle,
  toast,
} from "~/ui";
import {
  refreshAgentTools,
  setAgentToolEnabled,
  useAgentTools,
  useAgentToolsSettled,
} from "../data";
import { toolSummary, type AgentTool } from "../model";

/** Category → its tools, in the order the backend listed them. */
function groupByCategory(tools: AgentTool[]): [string, AgentTool[]][] {
  const groups = new Map<string, AgentTool[]>();
  for (const tool of tools) {
    const bucket = groups.get(tool.category);
    if (bucket) bucket.push(tool);
    else groups.set(tool.category, [tool]);
  }
  return [...groups.entries()];
}

/** The tool catalog, with a switch per tool. */
export function AgentToolsPanel(): JSX.Element {
  const tools = useAgentTools();
  const loaded = useAgentToolsSettled();

  const offCount = createMemo(
    () => (loaded.value() ?? []).filter((t) => !t.enabled).length,
  );

  const toggle = async (tool: AgentTool) => {
    try {
      await setAgentToolEnabled(tool.name, !tool.enabled);
    } catch (err) {
      const action = tool.enabled ? "off" : "on";
      toast.error(`Couldn't turn ${action} ${tool.name}. ${errorText(err)}`);
    }
  };

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="agent-tools"
        status={
          <Show when={offCount()}>
            <StatusFlag>{`${offCount()} OFF`}</StatusFlag>
          </Show>
        }
      />
      <Resource
        data={tools}
        errorMessage="Couldn't read the tools"
        onRetry={refreshAgentTools}
        isEmpty={(list) => list.length === 0}
        empty={<EmptyState icon="cpu" message="No tools registered" />}
      >
        {(list) => {
          const grouped = createMemo(() => groupByCategory(list()));
          const hasDormant = createMemo(() => list().some((t) => t.dormant));
          return (
            <Stack gap={4}>
              <Text variant="caption" tone="dim">
                A tool switched off here is never offered to Talos or a
                sub-agent: in your threads, in routines, and when a run waiting
                for your approval resumes.
              </Text>
              <Show when={hasDormant()}>
                <Text variant="caption" tone="dim">
                  A tool marked DORMANT is on. It stays out of the opening tool
                  list until Talos loads its group for a task.
                </Text>
              </Show>
              {/* Keyed by name: every flip refetches, and an open row must stay. */}
              <For each={grouped()} keyed={([category]) => category}>
                {(group) => (
                  <Stack gap={3} class="pt-3">
                    <Text variant="plate" tone="dim">
                      {group()[0]}
                    </Text>
                    <For each={group()[1]} keyed={(tool) => tool.name}>
                      {(tool) => (
                        <ToolRow
                          tool={tool()}
                          onToggle={() => void toggle(tool())}
                        />
                      )}
                    </For>
                  </Stack>
                )}
              </For>
            </Stack>
          );
        }}
      </Resource>
    </Stack>
  );
}

function ToolRow(props: {
  tool: AgentTool;
  onToggle: () => void;
}): JSX.Element {
  const summary = () => toolSummary(props.tool.description);
  return (
    <Row align="center" justify="between" gap={4}>
      <Stack gap={1} class="min-w-0">
        <Row align="center" gap={2} class="flex-wrap">
          <Text variant="label" tone="default" class="break-all">
            {props.tool.name}
          </Text>
          <Show when={props.tool.dormant}>
            <StatusFlag>DORMANT</StatusFlag>
          </Show>
        </Row>
        <CodeSpanText tone="dim">{summary()}</CodeSpanText>
        <Show when={summary() !== props.tool.description}>
          <Disclosure label="What Talos is told">
            <Text variant="caption" tone="dim" class="whitespace-pre-wrap">
              {props.tool.description}
            </Text>
          </Disclosure>
        </Show>
      </Stack>
      <Toggle
        aria-label={props.tool.name}
        checked={props.tool.enabled}
        onChange={props.onToggle}
      />
    </Row>
  );
}
