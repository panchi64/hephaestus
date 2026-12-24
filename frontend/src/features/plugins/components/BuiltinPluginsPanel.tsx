import { For } from "solid-js";
import type { JSX } from "@solidjs/web";
import { failureText } from "~/features/library/model";
import { Resource, SettingList, SettingRow, Text, Toggle, toast } from "~/ui";
import {
  refreshBuiltinPlugins,
  switchBuiltinPlugin,
  useBuiltinPlugins,
  type BuiltinPluginOut,
} from "../builtin";
import { contributionCounts } from "../model";

const contributionSummary = (plugin: BuiltinPluginOut): string =>
  contributionCounts(plugin.contributions).join(" · ");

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
        <SettingList label="Built in">
          <For each={rows()}>
            {(plugin) => (
              <SettingRow
                label={plugin.title}
                description={plugin.description}
                status={
                  <Text variant="micro" tone="dim">
                    {contributionSummary(plugin)}
                  </Text>
                }
              >
                <Toggle
                  checked={plugin.enabled}
                  aria-label={plugin.title}
                  onChange={(next) => void flip(plugin, next)}
                />
              </SettingRow>
            )}
          </For>
        </SettingList>
      )}
    </Resource>
  );
}
