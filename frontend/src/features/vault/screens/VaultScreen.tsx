import { createSignal, Show } from "solid-js";
import type { Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  DirectoryScreen,
  errorText,
  Resource,
  Stack,
  StatusFlag,
  toast,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import {
  deleteVaultEntry,
  lockVault,
  refreshEntries,
  refreshState,
  useVaultEntries,
  useVaultState,
} from "../data";
import { AddCredentialDialog } from "../components/AddCredentialDialog";
import { CredentialRow } from "../components/CredentialRow";
import { VaultGate } from "../components/VaultGate";
import { vaultBadge, type VaultState } from "../model";

export function VaultScreen(): JSX.Element {
  const state = useVaultState();
  return (
    <Resource data={state} onRetry={refreshState}>
      {(s) => <VaultBody state={s} />}
    </Resource>
  );
}

function VaultBody(props: { state: Accessor<VaultState> }): JSX.Element {
  const locked = () => props.state().locked;
  const entries = useVaultEntries(() => !locked());
  const [addOpen, setAddOpen] = createSignal(false);

  const lock = async () => {
    try {
      await lockVault();
      toast.success("Vault locked");
    } catch (err) {
      toast.error(`Couldn't lock the vault: ${errorText(err)}`);
    }
  };

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="vault"
        status={
          <StatusFlag status={vaultBadge(props.state()).status}>
            {vaultBadge(props.state()).label}
          </StatusFlag>
        }
        actions={
          <Show when={!locked()}>
            <Button leading="lock" onClick={() => void lock()}>
              Lock
            </Button>
            <Button
              variant="primary"
              leading="plus"
              onClick={() => setAddOpen(true)}
            >
              Add credential
            </Button>
          </Show>
        }
      />

      <Show
        when={!locked()}
        fallback={<VaultGate configured={props.state().configured} />}
      >
        <DirectoryScreen
          items={() => entries() ?? []}
          onRetry={refreshEntries}
          panelLabel="Credentials"
          searchPlaceholder="Search by name or URL…"
          search={(e) => `${e.name} ${e.url} ${e.username}`}
          sorts={{
            name: {
              label: "Name",
              compare: (a, b) => a.name.localeCompare(b.name),
            },
            url: {
              label: "URL",
              compare: (a, b) => a.url.localeCompare(b.url),
            },
          }}
          initialSort="name"
          initialDir="asc"
          empty={{
            icon: "key",
            message: "No credentials",
            hint: "Nothing is stored in the vault yet. To add a login, choose Add credential.",
          }}
          noMatch={{ hint: "No credentials match your search." }}
          remove={{
            confirm: (entry) => ({
              title: `Delete "${entry.name}"?`,
              detail:
                "This credential is permanently removed from the vault and can't be recovered.",
              confirmLabel: "Delete",
              tone: "alert",
            }),
            run: (entry) => deleteVaultEntry(entry.id),
            success: (entry) => `Deleted "${entry.name}"`,
            failure: (err) =>
              `Couldn't delete the credential: ${errorText(err)}`,
          }}
        >
          {(entry, actions) => (
            <CredentialRow entry={entry} onDelete={actions.remove} />
          )}
        </DirectoryScreen>
      </Show>

      <Show when={addOpen()}>
        <AddCredentialDialog onClose={() => setAddOpen(false)} />
      </Show>
    </Stack>
  );
}
