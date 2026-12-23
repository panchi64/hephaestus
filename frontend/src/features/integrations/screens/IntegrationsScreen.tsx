import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  countStatus,
  confirmThen,
  EmptyState,
  errorText,
  Resource,
  Stack,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { createInFlight } from "~/lib/inFlight";
import { createSettled } from "~/lib/settled";
import {
  deleteIntegration,
  refreshIntegrations,
  setIntegrationActionPolicy,
  testIntegration,
  useIntegrations,
} from "../data";
import { AddConnectorDialog } from "../components/AddConnectorDialog";
import { ConfigureConnectorDialog } from "../components/ConfigureConnectorDialog";
import { ConnectorCard } from "../components/ConnectorCard";
import type { Integration } from "../model";

export function IntegrationsScreen(): JSX.Element {
  const integrations = useIntegrations();
  const settled = createSettled(integrations);

  const [addOpen, setAddOpen] = createSignal(false);
  const [editing, setEditing] = createSignal<Integration | null>(null);
  const testing = createInFlight();

  async function runTest(integration: Integration) {
    await testing.run(integration.id, async () => {
      try {
        // A rejected credential answers 200 with the reason, not a thrown error.
        const tested = await testIntegration(integration.id);
        if (tested.status === "ok") {
          toast.success(`"${tested.name}" answered — the credential works.`);
        } else {
          toast.error(
            `Couldn't reach "${tested.name}": ${tested.errorMessage ?? "it didn't answer"}`,
          );
        }
      } catch (err) {
        toast.error(`Couldn't test "${integration.name}": ${errorText(err)}`);
      }
    });
  }

  async function setActionPolicy(
    integrationId: string,
    actionName: string,
    patch: { enabled?: boolean; trusted?: boolean },
  ) {
    try {
      await setIntegrationActionPolicy(integrationId, actionName, patch);
    } catch (err) {
      toast.error(`Couldn't update "${actionName}": ${errorText(err)}`);
    }
  }

  const removeIntegration = (integration: Integration) =>
    confirmThen({
      title: `Delete "${integration.name}"?`,
      detail:
        "Its stored credential is deleted and Talos loses its actions. This can't be undone.",
      confirmLabel: "Delete",
      tone: "alert",
      run: () => deleteIntegration(integration.id),
      success: `Deleted "${integration.name}"`,
      failure: (err) =>
        `Couldn't delete "${integration.name}": ${errorText(err)}`,
    });

  const configuredCount = (rows: Integration[]) =>
    rows.filter((i) => i.configured).length;

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="integrations"
        status={
          <Show when={!settled.failed() && settled.value()}>
            {(rows) => (
              <StatusFlag
                status={countStatus(configuredCount(rows()))}
              >{`${configuredCount(rows())} configured`}</StatusFlag>
            )}
          </Show>
        }
        actions={
          <Button
            variant="primary"
            leading="plus"
            onClick={() => setAddOpen(true)}
          >
            Add connector
          </Button>
        }
      />

      <Resource
        data={integrations}
        onRetry={refreshIntegrations}
        loadingLabel="Loading integrations"
        isEmpty={(rows) => rows.length === 0}
        empty={
          <EmptyState
            icon="plug"
            message="No integrations"
            hint="Connectors let Talos reach a third-party service — GitHub, Jira, Slack — with a credential you store here. To set one up, choose Add connector."
          />
        }
      >
        {(rows) => (
          <Stack gap={4}>
            <Text variant="caption" tone="dim">
              Every connector action asks for your approval before it runs until
              you trust it — one action at a time, never a whole connector.
            </Text>
            <For each={rows()} keyed={(int) => int.id}>
              {(int) => (
                <ConnectorCard
                  integration={int()}
                  busy={testing.has(int().id)}
                  onSetActionPolicy={setActionPolicy}
                  onTest={runTest}
                  onConfigure={setEditing}
                  onDelete={removeIntegration}
                />
              )}
            </For>
          </Stack>
        )}
      </Resource>

      <Show when={addOpen()}>
        <AddConnectorDialog onClose={() => setAddOpen(false)} />
      </Show>
      <Show when={editing()}>
        {(int) => (
          <ConfigureConnectorDialog
            integration={int()}
            onClose={() => setEditing(null)}
          />
        )}
      </Show>
    </Stack>
  );
}
