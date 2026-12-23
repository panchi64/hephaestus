import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Panel, Stack, Text } from "~/ui";
import { isMac } from "~/lib/keymap";
import { SHORTCUT_GROUPS, formatChord } from "~/lib/shortcuts";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";

/** The list of keyboard shortcuts, read-only: one panel per place they apply. */
export function KeyboardSection(): JSX.Element {
  const mac = isMac();
  return (
    <Stack gap={4}>
      <SettingsPageHeader section="keyboard" />
      <For each={SHORTCUT_GROUPS}>
        {(group) => (
          <Panel
            label={group.label}
            flush
            meta={
              <Show when={group.scope}>
                <Text variant="caption" tone="dim">
                  {group.scope}
                </Text>
              </Show>
            }
          >
            <For each={group.shortcuts}>
              {(shortcut) => (
                <div class="flex items-center justify-between gap-4 border-b border-line px-3 py-2 last:border-b-0">
                  <Text variant="body" tone="default">
                    {shortcut.action}
                  </Text>
                  <Text
                    as="kbd"
                    variant="micro"
                    tone="bright"
                    class="shrink-0 border border-line-strong px-2 py-0.5"
                  >
                    {formatChord(shortcut.keys, mac)}
                  </Text>
                </div>
              )}
            </For>
          </Panel>
        )}
      </For>
    </Stack>
  );
}
