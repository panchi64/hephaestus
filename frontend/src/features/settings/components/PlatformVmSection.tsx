import type { JSX } from "@solidjs/web";
import { Button, confirmThen, errorText, Panel, Stack, StatusFlag } from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { FirstRead } from "./FirstRead";
import { SettingRow } from "./SettingRow";
import { forgetBrowserProfile, resetVm, useVmState } from "../data";
import { vmStateLabel, vmStateTone } from "../vmDto";

export function PlatformVmSection(): JSX.Element {
  const vm = useVmState();

  const reset = (): Promise<boolean> =>
    confirmThen({
      title: "Reset the VMs?",
      detail:
        "Restarts the services VM and deletes every thread's VM. Running commands are interrupted; files stay on the host.",
      confirmLabel: "Reset VM",
      tone: "alert",
      run: resetVm,
      failure: (err) => `Couldn't reset the VM. ${errorText(err)}`,
    });

  const forgetLogins = (): Promise<boolean> =>
    confirmThen({
      title: "Log Talos's browser out of every site?",
      detail:
        "Every thread's browser closes and the shared logins are deleted. You will need to log in again.",
      confirmLabel: "Log out everywhere",
      tone: "alert",
      run: forgetBrowserProfile,
      success: "Talos's browser is logged out of every site.",
      failure: (err) =>
        `Couldn't clear the browser's logins. ${errorText(err)}`,
    });

  return (
    <Stack gap={6}>
      <SettingsPageHeader section="platform-vm" />
      <Panel>
        <FirstRead read={vm} failed="Couldn't read the VM's status">
          {(state) => (
            <Stack gap={3}>
              <SettingRow
                label="Status"
                description={
                  state().detail ??
                  "Runs agent code, previews, web search and web fetch."
                }
              >
                <StatusFlag
                  dot
                  pulse={state().state === "starting"}
                  status={vmStateTone(state().state)}
                >
                  {vmStateLabel(state().state)}
                </StatusFlag>
              </SettingRow>
              <SettingRow
                label="Reset VM"
                description="Restarts the services VM and deletes every thread's VM. Web services restart on their own."
              >
                <Button
                  variant="danger"
                  size="sm"
                  disabled={state().state === "starting"}
                  disabledReason="The VM is still starting."
                  onClick={() => void reset()}
                >
                  Reset VM
                </Button>
              </SettingRow>
              <SettingRow
                label="Browser logins"
                description="One profile, shared by every thread's browser."
              >
                <Button
                  variant="danger"
                  size="sm"
                  onClick={() => void forgetLogins()}
                >
                  Log out everywhere
                </Button>
              </SettingRow>
            </Stack>
          )}
        </FirstRead>
      </Panel>
    </Stack>
  );
}
