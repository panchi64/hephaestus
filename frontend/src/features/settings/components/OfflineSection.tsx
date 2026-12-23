import type { JSX } from "@solidjs/web";
import {
  errorText,
  SettingList,
  SettingRow,
  Stack,
  StatusFlag,
  Toggle,
  toast,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { FirstRead } from "./FirstRead";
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
        ? "Offline · manual"
        : "Offline · no connectivity";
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
      <FirstRead read={offline} failed="Couldn't read offline mode">
        {(state) => (
          <SettingList>
            <SettingRow
              label="Status"
              description="Offline, web search and fetch are suspended and Talos's web tools are hidden. They return when you're back online."
            >
              <StatusFlag
                status={state().effectiveOffline ? "warn" : "nominal"}
              >
                {offlineLabel(state())}
              </StatusFlag>
            </SettingRow>
            <SettingRow
              label="Offline now"
              description="Stops the web services at once, whatever the connection."
            >
              <Toggle
                aria-label="Offline mode"
                checked={state().manualOffline}
                onChange={(on) =>
                  void toggleOffline(() => setOfflineManual(on), "offline mode")
                }
              />
            </SettingRow>
            <SettingRow
              label="Auto-detect"
              description="Goes offline when the internet connection drops, and comes back when it returns."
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
          </SettingList>
        )}
      </FirstRead>
    </Stack>
  );
}
