import { query, revalidate } from "@solidjs/router";
import { createEffect, createMemo, type Accessor } from "solid-js";
import { privateUnlocked } from "~/features/private";
import { api } from "~/lib/api";
import { createAppRoot } from "~/lib/appRoot";
import { contextWindow as windowLabel, num } from "~/lib/format";
import { useNotifications } from "~/lib/stores/notifications";
import { usePoll } from "~/lib/usePoll";
import type { ActionTone } from "~/ui";
import type {
  ActiveRun,
  CapabilityHealth,
  Overview,
  SystemStat,
} from "./model";

interface CapabilityDTO {
  key: string;
  label: string;
  status: CapabilityHealth["status"];
  detail: string;
  critical: boolean;
  remediation_section: string | null;
}

interface OverviewDTO {
  version: string;
  endpoint_count: number;
  conversation_count: number;
  memory_count: number;
  capabilities: CapabilityDTO[];
}

interface RunDTO {
  id: string;
  kind: string;
  status: string;
  // Snake_case on the wire: unlike the two below, `RunView` (`routes/runs.py`) gives
  // these no serialization alias.
  created_at: string;
  started_at?: string | null;
  ended_at?: string | null;
  conversationId?: string | null;
  conversationTitle?: string | null;
  awaiting_kind?: ActionTone | null;
}

function toCapability(dto: CapabilityDTO): CapabilityHealth {
  return {
    key: dto.key,
    label: dto.label,
    status: dto.status,
    detail: dto.detail,
    critical: dto.critical,
    remediationSection: dto.remediation_section ?? undefined,
  };
}

function toOverview(dto: OverviewDTO): Overview {
  return {
    version: dto.version,
    endpointCount: dto.endpoint_count,
    conversationCount: dto.conversation_count,
    memoryCount: dto.memory_count,
    capabilities: dto.capabilities.map(toCapability),
  };
}

/** Human readout for an active run's status (the IN FLIGHT detail column). */
const RUN_STATUS_LABEL: Record<string, string> = {
  running: "RUNNING",
  queued: "QUEUED",
  // The ask's own label rides the readout (`runStateSpec`); a second one here would
  // print the same wait twice.
  awaiting_input: "",
};

function toActiveRun(dto: RunDTO): ActiveRun {
  const status = (dto.status as ActiveRun["status"]) ?? "running";
  return {
    id: dto.id,
    kind: dto.kind.toUpperCase(),
    // A run has no title of its own, and its thread may not be titled yet.
    label: dto.conversationTitle ?? `${dto.kind} run`,
    status,
    detail: RUN_STATUS_LABEL[dto.status] ?? dto.status.toUpperCase(),
    awaitingKind: dto.awaiting_kind ?? undefined,
    // No `created_at` fallback: a queued run's clock would show queue time as run time.
    startedAt: dto.started_at ?? undefined,
    endedAt: dto.ended_at ?? undefined,
    conversationId: dto.conversationId ?? undefined,
  };
}

/** The telemetry strip as labelled cells, in glance order. Only facts the
 *  backend actually reports — no fabricated tok/s, VRAM, or uplink. The active
 *  model + its context window are the top-bar picker's live selection (passed
 *  in), not a backend-bound default. */
export function overviewBand(
  o: Overview,
  activeModel: string,
  contextWindow: number | null,
): SystemStat[] {
  const band: SystemStat[] = [{ label: "MODEL", value: activeModel || "—" }];
  if (contextWindow != null)
    band.push({ label: "CTX", value: windowLabel(contextWindow) });
  band.push(
    { label: "THREADS", value: num(o.conversationCount, 0) },
    { label: "MEMORIES", value: num(o.memoryCount, 0) },
    { label: "ENDPOINTS", value: num(o.endpointCount, 0) },
    { label: "VERSION", value: o.version },
  );
  return band;
}

async function fetchOverview(): Promise<Overview> {
  return toOverview(await api.get<OverviewDTO>("/overview"));
}

async function fetchActiveRuns(): Promise<ActiveRun[]> {
  // The backend already defaults to active-only; pass it explicitly so this
  // call reads as scoped rather than relying on an implicit server default.
  const rows = await api.get<RunDTO[]>("/runs?active=true");
  return rows.map(toActiveRun);
}

const getOverview = query(fetchOverview, "dashboard-overview");
const getActiveRuns = query(fetchActiveRuns, "dashboard-active-runs");

export function refreshOverview(): void {
  revalidate(getOverview.key);
}

export function refreshActiveRuns(): void {
  revalidate(getActiveRuns.key);
}

// The Private area's lock decides whether private threads and runs are counted. App-wide,
// so a cached read from before a change is not shown when the dashboard next mounts.
createAppRoot(() =>
  createEffect(
    privateUnlocked,
    () => {
      refreshOverview();
      refreshActiveRuns();
    },
    { defer: true },
  ),
);

/** How often a mounted dashboard re-polls. Neither runs nor capabilities have a list
 *  feed to subscribe to (the run stream is per-run), so a modest interval keeps the
 *  page honest without a second SSE subscription. */
const POLL_INTERVAL_MS = 15_000;

export function useOverview(): Accessor<Overview> {
  return useLiveRead(() => getOverview(), refreshOverview);
}

export function useActiveRuns(): Accessor<ActiveRun[]> {
  return useLiveRead(() => getActiveRuns(), refreshActiveRuns);
}

/** A dashboard read kept fresh by a poll while visible, a refresh on focus, and a refresh
 *  on any notification (a run ending, an approval needed, the VM going down). */
function useLiveRead<T>(
  read: () => Promise<T>,
  refresh: () => void,
): Accessor<T> {
  usePoll(refresh, POLL_INTERVAL_MS, { visibleOnly: true, onFocus: true });

  // `items` is a fresh array on every created/updated notification (the store's
  // upsert always replaces it — see `~/lib/stores/notifications`), so tracking its
  // reference is enough to catch both kinds without inspecting event types.
  const notifications = useNotifications();
  createEffect(
    () => notifications.items,
    () => refresh(),
    { defer: true },
  );

  return createMemo(read);
}
