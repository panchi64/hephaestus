import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import {
  Button,
  confirmThen,
  EmptyState,
  errorText,
  Panel,
  Resource,
  Row,
  Stack,
  StatusFlag,
  Text,
  Toggle,
  toast,
} from "~/ui";
import {
  deleteSearchProvider,
  refreshSearchProviders,
  updateSearchProvider,
  useSearchProviders,
  useSearchProvidersSettled,
  useWebSearchReadout,
} from "../data";
import type { SearchProvider } from "../model";
import { SearchProviderDialog } from "./SearchProviderDialog";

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

  const builtIn = () => (
    <Row align="center" justify="between" gap={3} class="py-2">
      <Stack gap={1} class="min-w-0">
        <Text
          variant="label"
          tone={readout().source === "built-in" ? "bright" : "dim"}
        >
          Built-in SearXNG
        </Text>
        <Text variant="caption" tone="dim">
          {readout().source === "built-in"
            ? "Used while no instance of your own is enabled."
            : "Standing by while your instance is enabled."}
        </Text>
      </Stack>
      <Text
        variant="micro"
        tone={readout().source === "built-in" ? readout().tone : "dim"}
        class="font-mono uppercase"
      >
        {readout().source === "built-in" ? readout().label : "Standby"}
      </Text>
    </Row>
  );

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="web-search"
        actions={
          <Button
            variant="primary"
            size="sm"
            leading="plus"
            onClick={() => openForm(null)}
          >
            Add search provider
          </Button>
        }
      />
      <Panel>
        <Stack gap={4}>
          <Text variant="caption" tone="dim">
            Web search runs on a built-in SearXNG instance. Add your own to use
            it instead: the first enabled one is used, and the rest stay as
            alternates. Your instance needs JSON output enabled.
          </Text>
          <Resource
            data={providers}
            errorMessage="Couldn't read the search providers"
            onRetry={refreshSearchProviders}
          >
            {(list) => (
              <>
                {builtIn()}
                <Show
                  when={list().length}
                  fallback={
                    <EmptyState
                      icon="search"
                      message="No instance of your own"
                      hint="Add a search provider to use your own SearXNG instance instead of the built-in one."
                    />
                  }
                >
                  <Stack gap={0}>
                    <For each={list()}>
                      {(p) => (
                        <Row
                          align="center"
                          justify="between"
                          gap={3}
                          class="flex-wrap py-2"
                        >
                          <Stack gap={1} class="min-w-0 flex-1 basis-60">
                            <Row gap={2} align="center">
                              <Text
                                variant="label"
                                tone={p.enabled ? "bright" : "dim"}
                              >
                                {p.name}
                              </Text>
                              <Show when={p.hasApiKey}>
                                <StatusFlag status="nominal">Key</StatusFlag>
                              </Show>
                            </Row>
                            <Text variant="micro" tone="dim" class="truncate">
                              {p.engines.length
                                ? `${p.baseUrl} · ${p.engines.join(", ")}`
                                : p.baseUrl}
                            </Text>
                          </Stack>
                          <span class="flex shrink-0 items-center gap-2">
                            <Toggle
                              aria-label={p.name}
                              checked={p.enabled}
                              onChange={() => void toggleEnabled(p)}
                            />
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
                          </span>
                        </Row>
                      )}
                    </For>
                  </Stack>
                </Show>
              </>
            )}
          </Resource>
        </Stack>
      </Panel>

      <SearchProviderDialog
        open={formOpen()}
        provider={editing()}
        onClose={() => setFormOpen(false)}
      />
    </Stack>
  );
}
