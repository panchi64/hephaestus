import { onSettled } from "solid-js";
import type { JSX } from "@solidjs/web";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import {
  lockPrivate,
  pinSet,
  privateStatus,
  privateUnlocked,
  refreshPrivateStatus,
  requestPin,
  setRelockMinutes,
} from "~/features/private";
import { Button, errorText, Panel, Stack, StatusFlag, toast } from "~/ui";
import { liveRead } from "../liveRead";
import { FirstRead } from "./FirstRead";
import { NumberSetting } from "./NumberSetting";
import { SettingRow } from "./SettingRow";

const RELOCK_MAX = 720;

export function PrivateChatsSection(): JSX.Element {
  const read = liveRead(async () => {
    await refreshPrivateStatus();
    return true;
  });
  onSettled(() => void read.refresh());

  const lockNow = async (): Promise<void> => {
    try {
      await lockPrivate();
    } catch (err) {
      toast.error(`Couldn't lock private threads. ${errorText(err)}`);
    }
  };

  const saveRelock = async (minutes: number): Promise<number | null> => {
    await setRelockMinutes(minutes);
    return privateStatus()?.relock_minutes ?? null;
  };

  return (
    <Stack gap={6}>
      <SettingsPageHeader section="private-chats" />
      <FirstRead read={read} failed="Couldn't read the Private area's status">
        {() => (
          <>
            <Panel>
              <Stack gap={3}>
                <SettingRow
                  label="Status"
                  description="Locked, private threads are hidden from the sidebar and from Talos. Open, Talos may find one, but each read asks you first."
                >
                  <StatusFlag status={privateUnlocked() ? "warn" : "idle"} dot>
                    {privateUnlocked() ? "OPEN" : "LOCKED"}
                  </StatusFlag>
                </SettingRow>
                <SettingRow
                  label="PIN"
                  description="Opens the Private area. Forgotten, it can be reset with your account password."
                  class="pt-3"
                >
                  <Button
                    onClick={() => void requestPin(pinSet() ? "change" : "set")}
                  >
                    {pinSet() ? "Change PIN" : "Set PIN"}
                  </Button>
                </SettingRow>
                <SettingRow
                  label="Lock now"
                  description="Shut the area before it locks on its own."
                >
                  <Button
                    disabled={!privateUnlocked()}
                    disabledReason="The area is already locked."
                    onClick={() => void lockNow()}
                  >
                    Lock
                  </Button>
                </SettingRow>
              </Stack>
            </Panel>
            <Panel>
              <Stack gap={3}>
                <NumberSetting
                  title="Lock after"
                  stored={privateStatus()?.relock_minutes ?? null}
                  placeholder="15"
                  max={RELOCK_MAX}
                  invalid={`Enter a number of minutes from 1 to ${RELOCK_MAX}.`}
                  noun="Relock time"
                  save={saveRelock}
                >
                  Minutes with no private thread opened or read before the area
                  locks itself. It also locks when you lock the app or sign out.
                </NumberSetting>
              </Stack>
            </Panel>
          </>
        )}
      </FirstRead>
    </Stack>
  );
}
