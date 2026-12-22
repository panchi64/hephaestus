import { query, revalidate } from "@solidjs/router";
import { createMemo, createSignal, onSettled, type Accessor } from "solid-js";
import { api } from "~/lib/api";
import type { ReindexStatusDTO } from "~/lib/api/models-types";
import { createSerialEdits } from "~/lib/serialEdits";
import { createSettled, type Settled } from "~/lib/settled";
import { usePoll } from "~/lib/usePoll";
import {
  fetchRoles,
  refreshEndpoints,
  setEndpointEnabled,
  setRoleBinding as bindRole,
  setSelectedModel,
  testEndpoint,
  useEndpoints,
  useProviders,
  useRoles,
  type ModelEndpoint,
} from "~/lib/stores/models";
import { liveRead, type LiveRead } from "./liveRead";
import type { EndpointFormValues } from "./components/EndpointForm";
import {
  toChatSettings,
  toChatSettingsBody,
  type ChatSettingsDTO,
} from "./chatSettingsDto";
import type {
  AgentTool,
  CapabilityHealth,
  ChoosableEntry,
  ChoosableModel,
  ChatSettings,
  EndpointInput,
  OfflineState,
  ReindexStatus,
  SearchProvider,
  SearchProviderInput,
  VmState,
  WebSearchReadout,
} from "./model";
import { webSearchReadout } from "./model";
import { toVmState, vmNeedsPolling, type VmStateDTO } from "./vmDto";
import {
  openThreadCleared,
  toClearResult,
  type ClearResult,
  type ClearResultDTO,
  type DataKind,
} from "./clearData";
import {
  closeThread,
  dropGoneDrafts,
  openThreadId,
  refreshSessions,
} from "~/features/chat/data";
import { refreshUploads } from "~/features/uploads/data";

// The endpoint catalog, the provider presets, and the role bindings (reads AND
// the role writes) are owned by the shared models store so the chat picker,
// and Settings share one fetch and one type each; this module owns
// the endpoint CRUD writes. Store-owned actions are re-exported here so the
// screen reaches everything through this one seam, including `setSelectedModel`:
// the Models page's chat card writes the same `main` binding as the composer's picker.
export {
  useEndpoints,
  useProviders,
  useRoles,
  testEndpoint,
  setEndpointEnabled,
  setSelectedModel,
};

/** Map form values to the backend's snake_case body. `apiKey` undefined is
 *  omitted (leave unchanged); "" clears it. */
function toBody(input: Partial<EndpointInput>): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (input.name !== undefined) body.name = input.name;
  if (input.baseUrl !== undefined) body.base_url = input.baseUrl;
  if (input.provider !== undefined) body.provider = input.provider;
  if (input.model !== undefined) body.model = input.model;
  if (input.apiKey !== undefined) body.api_key = input.apiKey;
  if (input.contextWindow !== undefined)
    body.context_window = input.contextWindow;
  if (input.maxConcurrentRuns !== undefined)
    body.max_concurrent_runs = input.maxConcurrentRuns;
  if (input.nativeTools !== undefined) body.native_tools = input.nativeTools;
  if (input.vision !== undefined) body.vision = input.vision;
  if (input.thinking !== undefined) body.thinking = input.thinking;
  if (input.effort !== undefined) body.effort = input.effort;
  if (input.enabled !== undefined) body.enabled = input.enabled;
  return body;
}

/* ── Endpoints (writes) ───────────────────────────────────────────────────── */

/** Create an endpoint and return its backend id (the caller needs
 *  it to test + auto-select the new connection; the Settings form ignores it). */
export async function createEndpoint(input: EndpointInput): Promise<string> {
  const created = await api.post<{ id: string }>(
    "/models/endpoints",
    toBody(input),
  );
  refreshEndpoints();
  return created.id;
}

export async function updateEndpoint(
  id: string,
  patch: Partial<EndpointInput>,
): Promise<void> {
  await api.patch(`/models/endpoints/${id}`, toBody(patch));
  refreshEndpoints();
}

/** Create `target`'s endpoint from form values, or update it; returns its id. */
export async function saveEndpointForm(
  target: ModelEndpoint | null,
  f: EndpointFormValues,
): Promise<string> {
  const cw = f.contextWindow.trim();
  const mcr = f.maxConcurrentRuns.trim();
  const model = f.model.trim();
  const fields = {
    name: f.name.trim(),
    baseUrl: f.baseUrl.trim(),
    provider: f.provider,
    contextWindow: cw ? Number(cw) : null,
    nativeTools: f.nativeTools,
    vision: f.vision,
    thinking: f.thinking,
  };
  if (target) {
    // Always send model so a cleared field unsets the default; the key is only sent
    // when typed (blank = leave the stored key unchanged).
    await updateEndpoint(target.id, {
      ...fields,
      maxConcurrentRuns: mcr ? Number(mcr) : 0,
      model,
      effort: f.effort,
      ...(f.apiKey ? { apiKey: f.apiKey } : {}),
    });
    return target.id;
  }
  return createEndpoint({
    ...fields,
    maxConcurrentRuns: mcr ? Number(mcr) : null,
    model: model || undefined,
    apiKey: f.apiKey || undefined,
    effort: f.effort || null,
  });
}

export async function deleteEndpoint(id: string): Promise<void> {
  await api.del(`/models/endpoints/${id}`);
  refreshEndpoints();
}

/* ── Role bindings ────────────────────────────────────────────────────────── */

/** A role's ordered chain (first = primary) and the model pinned on it. */
export interface RoleChain {
  endpointIds: string[];
  model: string | null;
}

const roleEdits = new Map<
  string,
  ReturnType<typeof createSerialEdits<RoleChain>>
>();

function editsOf(
  role: string,
): ReturnType<typeof createSerialEdits<RoleChain>> {
  const known = roleEdits.get(role);
  if (known) return known;
  const edits = createSerialEdits<RoleChain>(
    async () => {
      const bound = (await fetchRoles())[role];
      return {
        endpointIds: bound?.endpointIds ?? [],
        model: bound?.model ?? null,
      };
    },
    ({ endpointIds, model }) => bindRole(role, endpointIds, model),
  );
  roleEdits.set(role, edits);
  return edits;
}

/**
 * Applies one change to a role's binding, which the backend only replaces whole, and
 * refreshes this screen's embedding readouts. Rejects with the backend's reason, such as
 * the 422 for a non-embeddings model.
 *
 * @returns Whether it started a background re-embed, which only `embedding` can.
 */
export async function changeRoleBinding(
  role: string,
  edit: (current: RoleChain) => RoleChain,
): Promise<boolean> {
  await editsOf(role)(edit);
  void refreshCapabilityHealth(); // a bind can flip recall health
  // The backend re-embeds what a changed embedding model stranded: read the status it has
  // just started, so the live readout and its poller show it.
  if (role !== "embedding") return false;
  await refreshReindexStatus();
  return reindexStatus()?.state === "running";
}

/* Capability health, re-embed status, offline state and VM state are live reads: see
   `liveRead`. */

interface CapabilityDTO {
  key: string;
  status: string;
  detail: string;
}

/** Recall and web-search health off one `/overview` read, the home page's source of
 *  truth: the backend owns the verdict and Settings only renders it. */
const capabilityHealth = liveRead(async () => {
  const { capabilities } = await api.get<{ capabilities: CapabilityDTO[] }>(
    "/overview",
  );
  const health = (key: string): CapabilityHealth | null => {
    const cap = capabilities.find((c) => c.key === key);
    return cap
      ? {
          status: cap.status as CapabilityHealth["status"],
          detail: cap.detail,
        }
      : null;
  };
  return {
    embeddings: health("embeddings"),
    webSearch: health("web_search"),
  };
});

export const refreshCapabilityHealth = capabilityHealth.refresh;

/** Reads the embedding health, fetching it once when the caller mounts. */
export function useEmbeddingHealth(): Accessor<CapabilityHealth | null> {
  onSettled(() => void refreshCapabilityHealth());
  return () => capabilityHealth.value()?.embeddings ?? null;
}

/** What web search runs on: the built-in SearXNG, or the operator's own when one of
 *  `providers` is enabled. Fetches the health once when the caller mounts. */
export function useWebSearchReadout(
  providers: Accessor<readonly SearchProvider[] | undefined>,
): Accessor<WebSearchReadout> {
  onSettled(() => void refreshCapabilityHealth());
  return () =>
    webSearchReadout(
      capabilityHealth.value()?.webSearch ?? null,
      (providers() ?? []).filter((p) => p.enabled).length,
      capabilityHealth.failure() !== null,
    );
}

function toReindexStatus(d: ReindexStatusDTO): ReindexStatus {
  return {
    state: d.state,
    memories: d.memories,
    messages: d.messages,
    detail: d.detail,
    completedAt: d.completed_at,
  };
}

const [reindexStatus, setReindexStatus] = createSignal<ReindexStatus | null>(
  null,
);

/** Reads the re-embed status: fetched on mount, then polled while a re-embed runs. */
export function useReindexStatus(): Accessor<ReindexStatus | null> {
  const running = createMemo(() => reindexStatus()?.state === "running");
  usePoll(() => void refreshReindexStatus(), 1500, { while: running });
  onSettled(() => void refreshReindexStatus());
  return reindexStatus;
}

/** Poll the reindex status once (drives the live progress readout in place). */
export async function refreshReindexStatus(): Promise<void> {
  try {
    setReindexStatus(
      toReindexStatus(
        await api.get<ReindexStatusDTO>("/models/embedding/reindex"),
      ),
    );
  } catch {
    // Keep the last status on a transient poll failure.
  }
}

/** Manually re-embed memories + the chat index against the current embedding
 *  model (for a first index that failed, or to force a redo). The POST returns the
 *  freshly-started status, so the readout reflects it without a round-trip. */
export async function triggerReindex(): Promise<void> {
  setReindexStatus(
    toReindexStatus(
      await api.post<ReindexStatusDTO>("/models/embedding/reindex", {}),
    ),
  );
}

/* ── Web search providers ──────────────────────────────────────────────────── */

interface SearchProviderView {
  id: string;
  name: string;
  base_url: string;
  enabled: boolean;
  engines: string[];
  params: Record<string, unknown>;
  has_api_key: boolean;
}

/** The single snake_case→camel mapper for a provider row. */
function toSearchProvider(dto: SearchProviderView): SearchProvider {
  return {
    id: dto.id,
    name: dto.name,
    baseUrl: dto.base_url,
    enabled: dto.enabled,
    engines: dto.engines,
    params: dto.params,
    hasApiKey: dto.has_api_key,
  };
}

/** Map form values to the backend's snake_case body. `apiKey` undefined is
 *  omitted (leave unchanged); "" clears it. */
function toProviderBody(
  input: Partial<SearchProviderInput>,
): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (input.name !== undefined) body.name = input.name;
  if (input.baseUrl !== undefined) body.base_url = input.baseUrl;
  if (input.enabled !== undefined) body.enabled = input.enabled;
  if (input.engines !== undefined) body.engines = input.engines;
  if (input.params !== undefined) body.params = input.params;
  if (input.apiKey !== undefined) body.api_key = input.apiKey;
  return body;
}

async function fetchSearchProviders(): Promise<SearchProvider[]> {
  const rows = await api.get<SearchProviderView[]>("/search/providers");
  return rows.map(toSearchProvider);
}

const getSearchProviders = query(
  fetchSearchProviders,
  "settings:search-providers",
);

export function refreshSearchProviders(): void {
  revalidate(getSearchProviders.key);
}

/** An enabled provider overrides the built-in instance, so a write can flip search health. */
function providersChanged(): void {
  refreshSearchProviders();
  void refreshCapabilityHealth();
}

export function useSearchProviders(): Accessor<SearchProvider[]> {
  return createMemo(() => getSearchProviders());
}

/** The providers for readouts and lists that stay on screen while a write refetches; never waits. */
export function useSearchProvidersSettled(): Settled<SearchProvider[]> {
  return createSettled(useSearchProviders());
}

export async function createSearchProvider(
  input: SearchProviderInput,
): Promise<void> {
  await api.post("/search/providers", toProviderBody(input));
  providersChanged();
}

export async function updateSearchProvider(
  id: string,
  patch: Partial<SearchProviderInput>,
): Promise<void> {
  await api.patch(`/search/providers/${id}`, toProviderBody(patch));
  providersChanged();
}

export async function deleteSearchProvider(id: string): Promise<void> {
  await api.del(`/search/providers/${id}`);
  providersChanged();
}

/* ── Chat settings (turn budgets + conversation compaction) ──────────────────
   The two wire mappings live in `chatSettingsDto.ts`, not here: they are pure and
   worth pinning by a test, and this module reaches the network and the models store
   at import. */

const getChatSettings = query(
  async (): Promise<ChatSettings> =>
    toChatSettings(await api.get<ChatSettingsDTO>("/chat/settings")),
  "settings:chat",
);

export function useChatSettings(): Accessor<ChatSettings> {
  return createMemo(() => getChatSettings());
}

/** The stored settings for a form already on screen that seeds its fields from them; never waits. */
export function useChatSettingsSettled(): Settled<ChatSettings> {
  return createSettled(useChatSettings());
}

export function refreshChatSettings(): void {
  revalidate(getChatSettings.key);
}

/** Persist a subset of the chat preferences (an omitted field is left unchanged on the
 *  backend); returns the full stored settings. */
export async function saveChatSettings(
  patch: Partial<ChatSettings>,
): Promise<ChatSettings> {
  const saved = toChatSettings(
    await api.put<ChatSettingsDTO>("/chat/settings", toChatSettingsBody(patch)),
  );
  refreshChatSettings();
  return saved;
}

/* ── Offline mode ──────────────────────────────────────────────────────────────
   The backend can flip offline mode on its own when connectivity drops, so this is
   a live-polled read: `useOfflineState` polls so an auto-toggle shows up without a
   reload. */

interface OfflineStateDTO {
  manual_offline: boolean;
  auto_detect: boolean;
  online: boolean;
  effective_offline: boolean;
}

/** The single snake_case→camel mapper for the offline state. */
function toOfflineState(dto: OfflineStateDTO): OfflineState {
  return {
    manualOffline: dto.manual_offline,
    autoDetect: dto.auto_detect,
    online: dto.online,
    effectiveOffline: dto.effective_offline,
  };
}

const offline = liveRead(async () =>
  toOfflineState(await api.get<OfflineStateDTO>("/offline")),
);

/** Reads the offline state: fetched on mount, then polled while the caller lives. */
export function useOfflineState(): LiveRead<OfflineState> {
  usePoll(() => void offline.refresh(), 10_000);
  onSettled(() => void offline.refresh());
  return offline;
}

/** Apply a switch change and reflect the fresh state the PUT returns (so the readout
 *  updates without a round-trip). */
async function putOffline(
  body: { manual_offline: boolean } | { auto_detect: boolean },
): Promise<void> {
  offline.set(toOfflineState(await api.put<OfflineStateDTO>("/offline", body)));
}

/** Force offline mode on/off. */
export async function setOfflineManual(value: boolean): Promise<void> {
  await putOffline({ manual_offline: value });
}

/** Turn the auto-detect master switch on/off (does not itself force offline). */
export async function setOfflineAutoDetect(value: boolean): Promise<void> {
  await putOffline({ auto_detect: value });
}

/* ── Platform VM ───────────────────────────────────────────────────────────────
   A live read like offline mode: `useVmState` polls while the VM is starting. */

const vm = liveRead(async () => toVmState(await api.get<VmStateDTO>("/vm")));

/** Reads the VM state: fetched on mount, then polled only while the VM is starting. */
export function useVmState(): LiveRead<VmState> {
  const starting = createMemo(() => vmNeedsPolling(vm.value()?.state));
  usePoll(() => void vm.refresh(), 3_000, { while: starting });
  onSettled(() => void vm.refresh());
  return vm;
}

/** Restart the services VM, delete every thread's VM, and reflect the state the POST returns. */
export async function resetVm(): Promise<void> {
  vm.set(toVmState(await api.post<VmStateDTO>("/vm/reset")));
}

/** Log Talos's shared browser profile out of every site. */
export async function forgetBrowserProfile(): Promise<void> {
  await api.del("/browser/profile");
}

/** Permanently delete every item of one kind, then re-read the lists that showed them,
 *  failed or not, since a clear can fail partway. Notifications need no re-read: the
 *  store hears the `deleted` events. A chats clear that took the open thread restages
 *  the room. */
export async function clearData(kind: DataKind): Promise<ClearResult> {
  try {
    const result = toClearResult(
      await api.post<ClearResultDTO>(`/data/clear/${kind}`),
    );
    if (kind === "chats") {
      const open = openThreadId();
      if (open !== null && openThreadCleared(open, result)) closeThread(open);
    }
    return result;
  } finally {
    if (kind === "chats") {
      refreshSessions();
      void dropGoneDrafts();
    }
    if (kind === "chats" || kind === "uploads") refreshUploads();
  }
}

/* ── Agent tools ────────────────────────────────────────────────────────────────
   The catalog is the backend's — derived there from the live toolset registry, never
   enumerated here — so this is a plain read plus a per-tool flip. `/tools` is a
   snake_case surface whose field names are all single words, so the DTO and the model
   shape coincide and no mapper is needed. */

interface ChoosableModelDTO {
  endpoint_id: string;
  model: string;
  note: string;
  id: string;
  available: boolean;
  local: boolean;
}

const toChoosable = (dto: ChoosableModelDTO): ChoosableModel => ({
  endpointId: dto.endpoint_id,
  model: dto.model,
  note: dto.note,
  id: dto.id,
  available: dto.available,
  local: dto.local,
});

const readChoosableModels = async (): Promise<ChoosableModel[]> =>
  (await api.get<ChoosableModelDTO[]>("/models/choosable")).map(toChoosable);

const getChoosableModels = query(
  readChoosableModels,
  "settings:choosable-models",
);

/** The models Talos may pick for a spawned agent with no pin, as the operator saved
 *  them; an entry whose endpoint is gone reads `available: false`. */
export function useChoosableModels(): Accessor<ChoosableModel[]> {
  return createMemo(() => getChoosableModels());
}

export function refreshChoosableModels(): void {
  revalidate(getChoosableModels.key);
}

/** Applies one change to the stored list, which the backend only replaces whole. A new
 *  entry on a non-tool-calling endpoint is a 422, on a missing one a 404; an entry already
 *  saved stays even while unavailable. */
export const changeChoosableModels = createSerialEdits<
  readonly ChoosableEntry[]
>(readChoosableModels, async (entries) => {
  await api.put("/models/choosable", {
    models: entries.map((e) => ({
      endpoint_id: e.endpointId,
      model: e.model,
      note: e.note,
    })),
  });
  refreshChoosableModels();
});

const getAgentTools = query(
  () => api.get<AgentTool[]>("/tools"),
  "settings:tools",
);

export function useAgentTools(): Accessor<AgentTool[]> {
  return createMemo(() => getAgentTools());
}

/** The catalog for a panel whose toggles stay on screen while a flip refetches; never waits. */
export function useAgentToolsSettled(): Settled<AgentTool[]> {
  return createSettled(useAgentTools());
}

export function refreshAgentTools(): void {
  revalidate(getAgentTools.key);
}

/** Enable or disable one tool for Talos. The backend re-reads the stored set when
 *  it composes each turn, so this applies from the next run onward — including the
 *  resume of a run that is currently parked awaiting approval. */
export async function setAgentToolEnabled(
  name: string,
  enabled: boolean,
): Promise<void> {
  await api.put(`/tools/${encodeURIComponent(name)}`, { enabled });
  refreshAgentTools();
}
