/**
 * The side panel's per-conversation state, in localStorage.
 *
 * Reading is total: a record is JSON the operator can edit and outlives the code that
 * wrote it, so every field is checked and a view that no longer exists is dropped.
 */

import { createSignal } from "solid-js";
import { readLS, writeLS } from "~/lib/storage";
import { CLOSED_PANEL, clampRatio, type PanelState } from "./panel";
import { isSurfaceId, type SurfaceId } from "./surfaces";

export interface ViewSurfaceState {
  /** The version the operator pinned; null follows the newest. */
  pinnedKey: string | null;
  activeTab: "preview" | "code";
}

export interface SurfaceBags {
  view?: ViewSurfaceState;
}

export interface ViewportPersistedState {
  panel: PanelState;
  /** The view the operator last worked in, when two are on screen. */
  focused: SurfaceId | null;
  fullscreen: boolean;
  /** Reading size of code and diffs, in steps from the default. */
  fontStep: number;
  softWrap: boolean;
  surfaces: SurfaceBags;
  /** The newest item seen in each view that counts unseen ones. */
  seen: Partial<Record<SurfaceId, string>>;
}

export const DEFAULT_VIEW_SURFACE: ViewSurfaceState = {
  pinnedKey: null,
  activeTab: "preview",
};

const DEFAULT_STATE: ViewportPersistedState = {
  panel: CLOSED_PANEL,
  focused: null,
  fullscreen: false,
  fontStep: 0,
  softWrap: true,
  surfaces: {},
  seen: {},
};

const V5_KEY = "heph.chat.viewer.v5";
const V4_KEY = "heph.chat.viewer.v4";

type Json = Record<string, unknown>;

const asRecord = (value: unknown): Json | null =>
  typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Json)
    : null;

function readMap(key: string): Json {
  const raw = readLS(key);
  if (!raw) return {};
  try {
    return asRecord(JSON.parse(raw)) ?? {};
  } catch {
    return {};
  }
}

function parsePanel(value: unknown): PanelState {
  const raw = asRecord(value);
  if (!raw) return CLOSED_PANEL;
  const tab = isSurfaceId(raw.tab) ? raw.tab : null;
  const below = asRecord(raw.below);
  return {
    open: raw.open === true,
    tab,
    below:
      below && isSurfaceId(below.surface) && below.surface !== tab
        ? {
            surface: below.surface,
            ratio: clampRatio(
              typeof below.ratio === "number" ? below.ratio : 0.4,
            ),
          }
        : null,
  };
}

/** The first view a v4 layout named: its strips, then its pane tree, in reading order. */
function firstOfV4(layout: unknown): SurfaceId | null {
  const raw = asRecord(layout);
  if (!raw) return null;
  const inPane = (value: unknown): SurfaceId | null => {
    const node = asRecord(value);
    if (!node) return null;
    if (isSurfaceId(node.surface)) return node.surface;
    if (isSurfaceId(node.active)) return node.active;
    return inPane(node.a) ?? inPane(node.b);
  };
  const strips = Array.isArray(raw.strips) ? raw.strips : [];
  return inPane(raw.panels) ?? strips.find(isSurfaceId) ?? null;
}

/** v4 tiled any number of views; the one the operator was working in becomes the tab. */
function panelOfV4(raw: Json): PanelState {
  const shown = firstOfV4(raw.layout);
  return {
    open: shown !== null,
    tab: isSurfaceId(raw.focused)
      ? raw.focused
      : (shown ?? firstOfV4(raw.lastLayout)),
    below: null,
  };
}

function parseState(
  value: unknown,
  panelOf: (raw: Json) => PanelState,
): ViewportPersistedState {
  const raw = asRecord(value);
  if (!raw) return DEFAULT_STATE;
  const seen: Partial<Record<SurfaceId, string>> = {};
  for (const [id, key] of Object.entries(asRecord(raw.seen) ?? {}))
    if (isSurfaceId(id) && typeof key === "string") seen[id] = key;
  const view = asRecord(asRecord(raw.surfaces)?.view);
  return {
    panel: panelOf(raw),
    focused: isSurfaceId(raw.focused) ? raw.focused : null,
    fullscreen: raw.fullscreen === true,
    fontStep: typeof raw.fontStep === "number" ? raw.fontStep : 0,
    softWrap: typeof raw.softWrap === "boolean" ? raw.softWrap : true,
    surfaces: view
      ? {
          view: {
            pinnedKey:
              typeof view.pinnedKey === "string" ? view.pinnedKey : null,
            activeTab: view.activeTab === "code" ? "code" : "preview",
          },
        }
      : {},
    seen,
  };
}

/** A conversation's record, read from v4 until its first write. Never writes, so v4 stays
 *  intact for a rollback. */
function read(conversationId: string): ViewportPersistedState {
  const current = records[conversationId];
  if (current !== undefined)
    return parseState(current, (raw) => parsePanel(raw.panel));
  return parseState(earlier[conversationId], panelOfV4);
}

// Module-level, so the panel survives the screen remounting on navigation. Plain
// variables, so a read straight after a write sees it; the signal only reruns readers.
let records = readMap(V5_KEY);
let earlier = readMap(V4_KEY);
const [revision, setRevision] = createSignal(0);

/** Per-conversation panel state. `state()` is reactive; `patch` merges and persists. An
 *  effect passes the `id` it worked out its change for, since it can't read the open one. */
export function useViewportPersistence(conversationId: () => string): {
  state: () => ViewportPersistedState;
  patch: (p: Partial<ViewportPersistedState>, id?: string) => void;
} {
  return {
    state: () => {
      revision();
      return read(conversationId());
    },
    patch: (p, id = conversationId()) => {
      records = { ...records, [id]: { ...read(id), ...p } };
      setRevision((n) => n + 1);
      writeLS(V5_KEY, JSON.stringify(records));
    },
  };
}

/** Test seam: drop the in-memory copies so the next read comes from storage. */
export function resetViewportPersistence(): void {
  records = readMap(V5_KEY);
  earlier = readMap(V4_KEY);
  setRevision((n) => n + 1);
}
