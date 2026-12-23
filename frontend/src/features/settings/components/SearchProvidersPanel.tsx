import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import {
  Button,
  confirmThen,
  errorText,
  Resource,
  SettingList,
  SettingRow,
  Stack,
  StatusFlag,
  Text,
  Toggle,
  toast,
  type Status,
} from "~/ui";
import {
  deleteSearchProvider,
  refreshSearchProviders,
  updateSearchProvider,
  useSearchProviders,
  useSearchProvidersSettled,
  useWebSearchReadout,
} from "../data";
import type { SearchProvider, WebSearchReadout } from "../model";
import { SearchProviderDialog } from "./SearchProviderDialog";

const READOUT_STATUS: Record<WebSearchReadout["tone"], Status> = {
  nominal: "nominal",
  warn: "warn",
  dim: "idle",
};

/** Web search: the built-in SearXNG, and the operator's own instances that override it. */
export function SearchProvidersPanel(): JSX.Element {
  const providers = useSearchProviders();
  const readout = useWebSearchReadout(useSearchProvidersSettled().value);

  const [formOpen, setFormOpen] = createSignal(false);
  const [editing, setEditing] = createSignal<SearchProvider | null>(null);
  const openForm = (p: SearchProvider | null) => {
    setEditing(p);
    setFormOpen(true);
  };

  const toggleEnabled = async (p: SearchProvider) => {
    try {
      await updateSearchProvider(p.id, { enabled: !p.enabled });
    } catch (err) {
      toast.error(`Couldn't update "${p.name}". ${errorText(err)}`);
    }
  };

  const remove = (p: SearchProvider): Promise<boolean> =>
    confirmThen({
      title: `Delete provider "${p.name}"?`,
      detail:
        "Web search falls back to the next enabled provider, or to the built-in SearXNG if none remain.",
      confirmLabel: "Delete",
      tone: "alert",
      run: () => deleteSearchProvider(p.id),
      success: "Provider deleted",
      failure: (err) => `Couldn't delete the provider. ${errorText(err)}`,
    });

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="web-search"
        actions={
          <Button
            variant="primary"
            leading="plus"
            onClick={() => openForm(null)}
          >
            Add search provider
          </Button>
        }
      />
      <Resource
        data={providers}
        errorMessage="Couldn't read the search providers"
        onRetry={refreshSearchProviders}
      >
        {(list) => (
          <SettingList>
            <SettingRow
              label="Built-in SearXNG"
              description={
                readout().source === "built-in"
                  ? "Used while no instance of your own is enabled."
                  : "Standing by while your instance is enabled."
              }
              hint="Add your own SearXNG instance to use it instead: the first enabled one is used, and the rest stay as alternates. Your instance needs JSON output enabled."
            >
              <StatusFlag
                status={
                  readout().source === "built-in"
                    ? READOUT_STATUS[readout().tone]
                    : "idle"
                }
              >
                {readout().source === "built-in" ? readout().label : "Standby"}
              </StatusFlag>
            </SettingRow>
            <For each={list()}>
              {(p) => (
                <SettingRow
                  label={p.name}
                  description={
                    <Text variant="micro" tone="dim" class="break-all">
                      {p.engines.length
                        ? `${p.baseUrl} · ${p.engines.join(", ")}`
                        : p.baseUrl}
                    </Text>
                  }
                  status={
                    <Show when={p.hasApiKey}>
                      <StatusFlag>Key set</StatusFlag>
                    </Show>
                  }
                >
                  <Button
                    variant="ghost"
                    size="sm"
                    leading="edit"
                    onClick={() => openForm(p)}
                  >
                    Edit
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    leading="trash"
                    onClick={() => void remove(p)}
                  >
                    Delete
                  </Button>
                  <Toggle
                    aria-label={p.name}
                    checked={p.enabled}
                    onChange={() => void toggleEnabled(p)}
                  />
                </SettingRow>
              )}
            </For>
          </SettingList>
        )}
      </Resource>

      <SearchProviderDialog
        open={formOpen()}
        provider={editing()}
        onClose={() => setFormOpen(false)}
      />
    </Stack>
  );
}
