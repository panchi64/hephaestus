import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { failureText } from "~/features/library/model";
import { Panel, Resource, Text, Toggle, toast } from "~/ui";
import {
  refreshBuiltinPlugins,
  switchBuiltinPlugin,
  useBuiltinPlugins,
  type BuiltinPluginOut,
} from "../builtin";

function contributionSummary(plugin: BuiltinPluginOut): string {
  return Object.entries(plugin.contributions)
    .map(([kind, items]) => `${items.length} ${kind.replaceAll("_", " ")}`)
    .join(" · ");
}

/** The plugins that ship with the platform, each with its switch. Switching one off
 *  takes its pages, tools and background work away until it is switched back on. */
export function BuiltinPluginsPanel(): JSX.Element {
  const plugins = useBuiltinPlugins();

  async function flip(
    plugin: BuiltinPluginOut,
    enabled: boolean,
  ): Promise<void> {
    try {
      await switchBuiltinPlugin(plugin.name, enabled);
    } catch (err) {
      toast.error(
        failureText(
          `Couldn't switch ${plugin.title} ${enabled ? "on" : "off"}`,
          err,
        ),
      );
    }
  }

  return (
    <Resource
      data={plugins}
      errorMessage="Couldn't load the built-in plugins"
      onRetry={refreshBuiltinPlugins}
      isEmpty={(rows) => rows.length === 0}
      empty={<></>}
    >
      {(rows) => (
        <Panel label="Built-in">
          <ul class="flex flex-col divide-y divide-line">
            <For each={rows()}>
              {(plugin) => (
                <li class="flex items-start justify-between gap-4 py-3">
                  <div class="flex min-w-0 flex-col gap-1">
                    <Text variant="label">{plugin.title}</Text>
                    <Text variant="micro" tone="dim">
                      {plugin.description}
                    </Text>
                    <Show when={contributionSummary(plugin)}>
                      <Text variant="micro" tone="dim">
                        {contributionSummary(plugin).toUpperCase()}
                      </Text>
                    </Show>
                  </div>
                  <Toggle
                    checked={plugin.enabled}
                    label={plugin.enabled ? "On" : "Off"}
                    onChange={(next) => void flip(plugin, next)}
                  />
                </li>
              )}
            </For>
          </ul>
        </Panel>
      )}
    </Resource>
  );
}
