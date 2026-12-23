import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState, Field, Panel, Resource, Stack } from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { dateTime, relativeTime } from "~/lib/format";
import { createSettled } from "~/lib/settled";
import { ExportPanel } from "../components/ExportPanel";
import { RestorePanel } from "../components/RestorePanel";
import { refreshBackup, useLastBackup } from "../data";
import { groupAmount, groupLabel } from "../groups";

export function BackupScreen(): JSX.Element {
  const lastBackup = useLastBackup();
  const last = createSettled(lastBackup);
  const exportedAt = () =>
    last.failed() ? undefined : last.value()?.createdAt;

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="backup"
        readouts={
          exportedAt()
            ? [{ label: "Last export", value: relativeTime(exportedAt()!) }]
            : []
        }
      />

      <Resource
        data={lastBackup}
        errorMessage="Couldn't load the last export"
        onRetry={refreshBackup}
        isEmpty={(b) => b === null}
        empty={
          <EmptyState
            message="No exports yet"
            hint="Choose a recovery passphrase below, then click Export backup."
          />
        }
      >
        {(b) => (
          <Show when={b()}>
            {(manifest) => (
              <Panel label={`Last export · ${dateTime(manifest().createdAt)}`}>
                <div class="grid grid-cols-2 gap-x-6 gap-y-4 md:grid-cols-4">
                  <For each={manifest().items}>
                    {(item) => (
                      <Field
                        label={groupLabel(item.name)}
                        value={groupAmount(item)}
                      />
                    )}
                  </For>
                </div>
              </Panel>
            )}
          </Show>
        )}
      </Resource>

      <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <ExportPanel />
        <RestorePanel />
      </div>
    </Stack>
  );
}
