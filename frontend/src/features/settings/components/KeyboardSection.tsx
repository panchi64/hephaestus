import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { ConsoleGroup, Stack, Text } from "~/ui";
import { isMac } from "~/lib/keymap";
import { SHORTCUT_GROUPS, formatChord } from "~/lib/shortcuts";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";

/** The list of keyboard shortcuts, read-only: one console group per place they apply. */
export function KeyboardSection(): JSX.Element {
  const mac = isMac();
  return (
    <Stack gap={4}>
      <SettingsPageHeader section="keyboard" />
      <For each={SHORTCUT_GROUPS}>
        {(group) => (
          <ConsoleGroup
            label={group.label}
            flush
            right={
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
                  <kbd class="shrink-0 border border-line-strong px-2 py-0.5 font-mono text-meta text-bright">
                    {formatChord(shortcut.keys, mac)}
                  </kbd>
                </div>
              )}
            </For>
          </ConsoleGroup>
        )}
      </For>
    </Stack>
  );
}
