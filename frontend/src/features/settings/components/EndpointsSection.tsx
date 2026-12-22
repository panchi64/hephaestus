import { createSignal, For } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  EmptyState,
  Panel,
  Resource,
  Stack,
  confirmThen,
  errorText,
  toast,
} from "~/ui";
import {
  providersListing,
  refreshEndpoints,
  type ModelEndpoint,
} from "~/lib/stores/models";
import {
  deleteEndpoint,
  setEndpointEnabled,
  testEndpoint,
  useEndpoints,
} from "../data";
import { useEndpointDiscovery } from "../useEndpointDiscovery";
import { EndpointFormDialog } from "./EndpointFormDialog";
import { EndpointRow } from "./EndpointRow";

export function EndpointsSection(): JSX.Element {
  const endpoints = useEndpoints();
  const discoveryFor = useEndpointDiscovery();

  // `null` while creating; the dialog seeds its fields from this on open.
  const [formOpen, setFormOpen] = createSignal(false);
  const [editing, setEditing] = createSignal<ModelEndpoint | null>(null);
  const openForm = (ep: ModelEndpoint | null) => {
    setEditing(ep);
    setFormOpen(true);
  };

  const providerName = (id: string): string =>
    (providersListing() ?? []).find((p) => p.id === id)?.displayName ?? id;

  const [testing, setTesting] = createSignal<string | null>(null);
  const runTest = async (ep: ModelEndpoint) => {
    if (testing()) return;
    setTesting(ep.id);
    try {
      const verdict = await testEndpoint(ep.id);
      if (verdict.status === "ok")
        toast.success(`"${ep.name}": ${verdict.errorDetail}`);
      else toast.error(`"${ep.name}": ${verdict.errorDetail}`);
    } catch (err) {
      toast.error(`Couldn't test "${ep.name}". ${errorText(err)}`);
    } finally {
      setTesting(null);
    }
  };

  const toggleEnabled = async (ep: ModelEndpoint) => {
    try {
      await setEndpointEnabled(ep.id, !ep.enabled);
    } catch (err) {
      toast.error(`Couldn't update "${ep.name}". ${errorText(err)}`);
    }
  };

  const remove = (ep: ModelEndpoint): Promise<boolean> =>
    confirmThen({
      title: `Delete endpoint "${ep.name}"?`,
      detail: "A model role using it falls back to the rest of its chain.",
      confirmLabel: "Delete",
      tone: "alert",
      run: () => deleteEndpoint(ep.id),
      success: "Endpoint deleted",
      failure: (err) => `Couldn't delete the endpoint. ${errorText(err)}`,
    });

  return (
    <>
      <Panel
        label="Model endpoints"
        meta={
          <Button
            variant="primary"
            size="sm"
            leading="plus"
            onClick={() => openForm(null)}
          >
            Add endpoint
          </Button>
        }
      >
        <Resource
          data={endpoints}
          errorMessage="Couldn't read the endpoints"
          onRetry={refreshEndpoints}
          isEmpty={(list) => (list ?? []).length === 0}
          empty={
            <EmptyState
              icon="cpu"
              message="No endpoints"
              hint="Add an OpenAI-compatible endpoint to pick its models in the composer."
            />
          }
        >
          {(list) => (
            <Stack gap={0}>
              <For each={list() ?? []}>
                {(ep) => (
                  <EndpointRow
                    endpoint={ep}
                    providerName={providerName(ep.provider)}
                    discovery={discoveryFor(ep.id)}
                    testing={testing() === ep.id}
                    onToggleEnabled={() => void toggleEnabled(ep)}
                    onTest={() => void runTest(ep)}
                    onEdit={() => openForm(ep)}
                    onDelete={() => void remove(ep)}
                  />
                )}
              </For>
            </Stack>
          )}
        </Resource>
      </Panel>

      <EndpointFormDialog
        open={formOpen()}
        endpoint={editing()}
        onClose={() => setFormOpen(false)}
      />
    </>
  );
}
