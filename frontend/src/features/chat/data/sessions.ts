/**
 * The thread list: one shared read of it, and the pins that reorder it. Every surface
 * shares both, or two of them could disagree about the list or its order.
 */

import {
  createEffect,
  createMemo,
  createSignal,
  type Accessor,
} from "solid-js";
import { createAppRoot } from "~/lib/appRoot";
import { createArrivalTracker } from "../arrivals";
import { api } from "~/lib/api";
import { createSettled, type Settled } from "~/lib/settled";
import { readLS, writeLS } from "~/lib/storage";
import type { ChatSummary } from "../model";
import { areaShut } from "../privateArea";
import { toSummary } from "./summaries";
import type { ConversationSummaryDTO } from "./wire";

const PINS_KEY = "heph.chat.pins";
function readPins(): Set<string> {
  try {
    const raw = readLS(PINS_KEY);
    return new Set(raw ? (JSON.parse(raw) as string[]) : []);
  } catch {
    return new Set();
  }
}
const [_pinned, _setPinned] = createSignal<Set<string>>(readPins());
export const pinnedIds = _pinned;
export function isPinned(id: string): boolean {
  return _pinned().has(id);
}
export function togglePin(id: string): void {
  const next = new Set(_pinned());
  if (next.has(id)) next.delete(id);
  else next.add(id);
  _setPinned(next);
  writeLS(PINS_KEY, JSON.stringify([...next]));
}

/** Pinned threads first (recency preserved within each group). */
export function orderSessions(list: ChatSummary[]): ChatSummary[] {
  const pins = _pinned();
  if (pins.size === 0) return list;
  const pinned = list.filter((s) => pins.has(s.id));
  const rest = list.filter((s) => !pins.has(s.id));
  return [...pinned, ...rest];
}

const [sessionsRevision, setSessionsRevision] = createSignal(0);
interface SessionsRead extends Settled<ChatSummary[]> {
  /** `value` before the lock is applied to it. */
  unfiltered: Accessor<ChatSummary[] | undefined>;
}

let sessionsRead: SessionsRead | undefined;
let reading = false;
/** Whether the list changed after the read in flight began. */
let outdated = false;

async function fetchSessions(): Promise<ChatSummary[]> {
  reading = true;
  outdated = false;
  const rows = await api.get<ConversationSummaryDTO[]>("/conversations");
  return rows.map(toSummary);
}

function readSessions(): SessionsRead {
  return (sessionsRead ??= createAppRoot(() => {
    const read = createSettled(
      createMemo(async () => {
        sessionsRevision();
        return fetchSessions();
      }),
    );
    createEffect(
      read.landed,
      () => {
        reading = false;
        if (outdated) refreshSessions();
      },
      { defer: true },
    );
    // The backend leaves private threads out while the area is shut, but the list held here
    // can be older than the lock, and stays if the backend can't be reached.
    const value = createMemo(() => {
      const list = read.value();
      return areaShut() && list?.some((s) => s.private)
        ? list.filter((s) => !s.private)
        : list;
    });
    return { ...read, value, unfiltered: read.value };
  }));
}

/** The list with its private rows even while the area is shut. For filing threads only;
 *  nothing read here may reach the screen. */
export const useUnfilteredSessions = (): Accessor<ChatSummary[] | undefined> =>
  readSessions().unfiltered;

/** The app-wide thread list, newest first, shared by the chat room and the nav rail.
 *
 *  It never waits: `refreshSessions()` runs after every turn, and a read that
 *  suspended would blank the page for each one. Undefined before the first read. */
export const useChatSessions = (): Accessor<ChatSummary[] | undefined> =>
  readSessions().value;

/** Whether the latest read of the list failed; the list then still holds the last good
 *  answer, if there was one. */
export const useChatSessionsFailed = (): Accessor<boolean> =>
  readSessions().failed;

/** What that read failed with; undefined once one succeeds. */
export const useChatSessionsError = (): Accessor<unknown> =>
  readSessions().error;

let arrivalsAccessor: Accessor<ReadonlySet<string>> | undefined;

/** The thread ids the latest read of the list added — what the rail traces in.
 *
 *  Beside the list so a remounting rail cannot forget what it already showed, and
 *  seeded by the first list that loads so the app's history never counts as arriving. */
export function useSessionArrivals(): Accessor<ReadonlySet<string>> {
  if (arrivalsAccessor) return arrivalsAccessor;
  const sessions = useChatSessions();
  return (arrivalsAccessor = createAppRoot(() => {
    let track: ((ids: readonly string[]) => ReadonlySet<string>) | undefined;
    return createMemo<ReadonlySet<string>>(() => {
      const list = sessions();
      if (!list) return new Set();
      const ids = list.map((s) => s.id);
      if (track) return track(ids);
      track = createArrivalTracker(ids);
      return new Set();
    });
  }));
}

/** Re-read the conversation list (after a turn, rename, or delete), dropping any read in
 *  flight. */
export function refreshSessions(): void {
  setSessionsRevision((n) => n + 1);
}

/** Re-read the list because the backend says it changed, after any read in flight. That one
 *  is let land: a run of changes that each dropped it would keep the list from updating. */
export function followSessionsChange(): void {
  if (reading) outdated = true;
  else refreshSessions();
}
