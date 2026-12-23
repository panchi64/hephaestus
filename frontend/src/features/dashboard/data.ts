import { query, revalidate } from "@solidjs/router";
import { createEffect, createMemo, onSettled, type Accessor } from "solid-js";
import { privateUnlocked } from "~/features/private";
import { api } from "~/lib/api";
import { createAppRoot } from "~/lib/appRoot";
import { useNotifications } from "~/lib/stores/notifications";
import type { ChatActivity } from "~/lib/runState";
import { usePoll } from "~/lib/usePoll";
import type { ActionTone } from "~/ui";
import type { ActiveRun, CapabilityHealth, Overview } from "./model";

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
  capabilities: CapabilityDTO[];
}

interface RunDTO {
  id: string;
  kind: string;
  /** Only live runs are asked for. */
  status: ChatActivity;
  // Snake_case on the wire: unlike the two below, `RunView` (`routes/runs.py`) gives
  // it no serialization alias.
  started_at?: string | null;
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
    capabilities: dto.capabilities.map(toCapability),
  };
}

function toActiveRun(dto: RunDTO): ActiveRun {
  return {
    id: dto.id,
    // A run has no title of its own, and its thread may not be titled yet.
    label:
      dto.conversationTitle ??
      `${dto.kind.charAt(0).toUpperCase()}${dto.kind.slice(1)} run`,
    status: dto.status,
    awaitingKind: dto.awaiting_kind ?? undefined,
    // No `created_at` fallback: a queued run's clock would show queue time as run time.
    startedAt: dto.started_at ?? undefined,
    conversationId: dto.conversationId ?? undefined,
  };
}

async function fetchOverview(): Promise<Overview> {
  return toOverview(await api.get<OverviewDTO>("/overview"));
}

async function fetchActiveRuns(): Promise<ActiveRun[]> {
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

/** Neither runs nor capabilities have a list feed (the run stream is per-run), so the
 *  dashboard polls. */
const POLL_INTERVAL_MS = 15_000;

/** `poll: false` is for the station bar, up on every page: it follows focus,
 *  notifications and Home's own poll of the same read. */
export function useOverview(
  options: { poll?: boolean } = {},
): Accessor<Overview> {
  return useLiveRead(() => getOverview(), refreshOverview, options.poll);
}

export function useActiveRuns(): Accessor<ActiveRun[]> {
  return useLiveRead(() => getActiveRuns(), refreshActiveRuns);
}

/** A dashboard read kept fresh by a poll while visible, a refresh on focus, and a refresh
 *  on any notification (a run ending, an approval needed, the VM going down). */
function useLiveRead<T>(
  read: () => Promise<T>,
  refresh: () => void,
  poll = true,
): Accessor<T> {
  if (poll) usePoll(refresh, POLL_INTERVAL_MS, { visibleOnly: true });
  onSettled(() => {
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  });

  // The store replaces `items` on every created or updated notification (see
  // `~/lib/stores/notifications`), so tracking its reference catches both.
  const notifications = useNotifications();
  createEffect(
    () => notifications.items,
    () => refresh(),
    { defer: true },
  );

  return createMemo(read);
}
