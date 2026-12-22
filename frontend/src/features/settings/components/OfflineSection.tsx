import type { JSX } from "@solidjs/web";
import { errorText, Panel, Stack, StatusFlag, Toggle, toast } from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { FirstRead } from "./FirstRead";
import { SettingRow } from "./SettingRow";
import {
  setOfflineAutoDetect,
  setOfflineManual,
  useOfflineState,
} from "../data";
import type { OfflineState } from "../model";

export function OfflineSection(): JSX.Element {
  const offline = useOfflineState();
  const offlineLabel = (s: OfflineState): string =>
    !s.effectiveOffline
      ? "Online"
      : s.manualOffline
        ? "OFFLINE · MANUAL"
        : "OFFLINE · NO CONNECTIVITY";
  const toggleOffline = async (action: () => Promise<void>, label: string) => {
    try {
      await action();
    } catch (err) {
      toast.error(`Couldn't update ${label}. ${errorText(err)}`);
    }
  };

  return (
    <Stack gap={6}>
      <SettingsPageHeader section="offline" />
      <Panel>
        <FirstRead read={offline} failed="Couldn't read offline mode">
          {(state) => (
            <Stack gap={3}>
              <SettingRow
                label="Status"
                description="When connectivity is lost, web search and fetch are suspended and Talos's web tools are hidden. They return when you're back online."
              >
                <StatusFlag
                  status={state().effectiveOffline ? "warn" : "nominal"}
                >
                  {offlineLabel(state())}
                </StatusFlag>
              </SettingRow>
              <SettingRow
                label="Offline now"
                description="Force offline immediately: stops the web services regardless of connectivity."
                class="pt-3"
              >
                <Toggle
                  aria-label="Offline mode"
                  checked={state().manualOffline}
                  onChange={(on) =>
                    void toggleOffline(
                      () => setOfflineManual(on),
                      "offline mode",
                    )
                  }
                />
              </SettingRow>
              <SettingRow
                label="Auto-detect"
                description="Go offline on its own when the internet connection drops, and come back when it returns."
              >
                <Toggle
                  aria-label="Auto-detect offline"
                  checked={state().autoDetect}
                  onChange={(on) =>
                    void toggleOffline(
                      () => setOfflineAutoDetect(on),
                      "auto-detect",
                    )
                  }
                />
              </SettingRow>
            </Stack>
          )}
        </FirstRead>
      </Panel>
    </Stack>
  );
}
