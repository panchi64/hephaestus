import { Errored, Loading, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  EmptyState,
  InstrumentBand,
  LoadingText,
  Resource,
  Stack,
  StatusFlag,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { dateTime, relativeTime } from "~/lib/format";
import { ExportPanel } from "../components/ExportPanel";
import { RestorePanel } from "../components/RestorePanel";
import { refreshBackup, useLastBackup } from "../data";
import { groupAmount, groupLabel } from "../groups";

export function BackupScreen(): JSX.Element {
  const lastBackup = useLastBackup();

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="backup"
        status={
          <Errored fallback={<></>}>
            <Loading fallback={<LoadingText />}>
              <Show when={lastBackup()}>
                {(b) => (
                  <StatusFlag status="nominal" dot>
                    {`LAST EXPORT: ${relativeTime(b().createdAt)}`}
                  </StatusFlag>
                )}
              </Show>
            </Loading>
          </Errored>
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
              <InstrumentBand
                items={[
                  {
                    label: "Last export created",
                    value: dateTime(manifest().createdAt),
                  },
                  ...manifest().items.map((item) => ({
                    label: groupLabel(item.name),
                    value: groupAmount(item),
                  })),
                ]}
              />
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
