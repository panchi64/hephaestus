/**
 * The side panel beside the conversation, as one thing: which view is selected, what is
 * pinned below it, how wide it is, what arrived unseen, and where focus goes when it
 * closes. The rules about the arrangement are in `viewport/panel.ts`; this binds them to
 * the open thread's data and its persisted state.
 *
 * The width is shared by every thread. Everything else is per conversation, so closing the
 * panel on one thread isn't undone by another's.
 */

import {
  createEffect,
  createMemo,
  createSignal,
  onSettled,
  type Accessor,
} from "solid-js";
import type { TaskItem } from "~/lib/stream/events";
import type { BrowserState } from "./browserState";
import type { BranchState, Subagent, ThreadChanges } from "./data";
import type {
  ChatMessage,
  HostCommand,
  PlanDocument,
  ViewSnapshotRef,
} from "./model";
import { collectCommands } from "./viewport/commandItems";
import {
  pinBelow,
  resizeBelow,
  selectTab,
  unpin,
  visiblePanel,
  type PanelState,
  type VisiblePanel,
} from "./viewport/panel";
import {
  DEFAULT_VIEW_SURFACE,
  useViewportPersistence,
  type ViewportPersistedState,
  type ViewSurfaceState,
} from "./viewport/persistence";
import {
  buildInventory,
  collectSources,
  type SourceInventory,
} from "./viewport/sourceItems";
import { arrivalClaims, createSurfaceSources } from "./viewport/surfaceSources";
import { SURFACE_IDS, type SurfaceId } from "./viewport/surfaces";
import {
  claimAutoOpen,
  collectViewItems,
  type ViewItem,
} from "./viewport/viewItems";
import {
  createPanelResize,
  observeAvailableWidth,
} from "./viewport/viewportWidth";

/** What the panel needs from the room's stream. */
export interface ViewportSource {
  messages: ChatMessage[];
  /** Whether a run is streaming into the thread. */
  sending: Accessor<boolean>;
  snapshots: Accessor<ViewSnapshotRef[]>;
  tasks: Accessor<TaskItem[]>;
  plan: Accessor<PlanDocument | null>;
  branch: () => BranchState | null | undefined;
  /** What the thread changed in the operator's own project folders. */
  changes: () => ThreadChanges | null | undefined;
  /** Re-read the changes and the branch, after the operator acts on either. */
  refetchChanges: () => void;
  subagents: Accessor<Subagent[]>;
  /** Re-read them, after the operator acts on one. */
  refetchSubagents: () => void;
  browser: BrowserState;
  toggleSnapshotKeeper: (snapshotId: string, keeper: boolean) => Promise<void>;
  /** What the views call the agent the thread runs as. */
  speaker: Accessor<string>;
}

/** The thread's data, for the views that draw it. */
interface ViewportData extends Pick<
  ViewportSource,
  | "sending"
  | "tasks"
  | "plan"
  | "branch"
  | "changes"
  | "refetchChanges"
  | "subagents"
  | "refetchSubagents"
  | "browser"
  | "speaker"
> {
  conversationId: () => string | null;
  items: Accessor<ViewItem[]>;
  /** Every command the thread has run, read off the transcript. */
  commands: Accessor<HostCommand[]>;
  /** Every source the thread has read, read off the transcript. */
  sources: Accessor<SourceInventory>;
}

/** The View's own controls. */
interface ViewControls {
  viewState: () => ViewSurfaceState;
  /** View items minted since the operator last saw the View. */
  unseenCount: () => number;
  /** Pin a version; picking the newest goes back to following it. */
  selectView: (key: string) => void;
  /** Open the View on a version. */
  openViewTo: (key: string) => void;
  requestTab: (tab: "preview" | "code") => void;
  pinPrev: () => void;
  pinNext: () => void;
  toggleKeeper: (item: ViewItem) => void;
}

export interface ChatViewport extends ViewportData, ViewControls {
  state: () => ViewportPersistedState;
  patch: (next: Partial<ViewportPersistedState>) => void;
  /** The views that have something to show, in tab order. */
  tabs: Accessor<SurfaceId[]>;
  available: (id: SurfaceId) => boolean;
  /** What is on screen, or null when the panel is shut. */
  visible: Accessor<VisiblePanel | null>;
  isOpen: (id: SurfaceId) => boolean;
  /** Whether a view is waiting on the operator. */
  needsOperator: (id: SurfaceId) => boolean;
  /** Whether a view got something new while another was on screen. */
  arrived: (id: SurfaceId) => boolean;
  /** Put a view on screen, opening the panel if it is shut. */
  showSurface: (id: SurfaceId) => void;
  /** The same, but closes the panel when that view is already on screen. */
  toggleSurface: (id: SurfaceId) => void;
  showBelow: (id: SurfaceId) => void;
  closeBelow: () => void;
  resizeBelow: (ratio: number) => void;
  /** The view the operator is working in; view-scoped key bindings gate on it. */
  focusedSurface: Accessor<SurfaceId | null>;
  setFocusedSurface: (id: SurfaceId) => void;
  /** The sub-agent whose view the Agents tab shows, by id; null for the roster. */
  selectedAgent: Accessor<string | null>;
  selectAgent: (id: string | null) => void;
  /** Put a sub-agent's view on screen. */
  openAgent: (id: string) => void;
  toggle: () => void;
  close: () => void;
  shown: () => boolean;
  /** Beside the conversation. */
  asideOpen: () => boolean;
  /** Covering the screen: below `lg`, or in full screen at any width. */
  sheetOpen: () => boolean;
  toggleFullscreen: () => void;
  /** Leave the sheet and give focus back to the panel's button. */
  closeSheet: () => void;
  liveWidth: () => number;
  onResize: (dx: number) => void;
  onResizeEnd: () => void;
  /** Whether focus is inside the panel, the gate on its key bindings. */
  hasFocus: () => boolean;
  focusPanel: () => void;
  focusTrigger: () => void;
  panelRef: (el: HTMLDivElement) => void;
  /** The row the conversation and the panel share their width in. */
  rowRef: (el: HTMLDivElement) => void;
  /** The header button that opens the panel. */
  triggerRef: (el: HTMLButtonElement) => void;
}

export function useChatViewport(
  currentId: () => string | null,
  source: ViewportSource,
): ChatViewport {
  const { state, patch } = useViewportPersistence(() => currentId() ?? "new");

  const items = createMemo(() =>
    collectViewItems(source.messages, source.snapshots()),
  );
  const commands = createMemo(() => collectCommands(source.messages));
  const inventory = createMemo(() =>
    buildInventory(collectSources(source.messages)),
  );
  const surfaces = createSurfaceSources({
    viewItems: items,
    tasks: source.tasks,
    plan: source.plan,
    branch: source.branch,
    changes: source.changes,
    subagents: source.subagents,
    commands,
    sources: inventory,
    browser: source.browser.available,
    browserStarted: source.browser.startedByAgent,
  });
  const available = (id: SurfaceId): boolean => surfaces[id].available();
  const tabs = createMemo(() => SURFACE_IDS.filter(available), {
    equals: (a, b) => a.length === b.length && a.every((id, i) => id === b[i]),
  });

  const visible = createMemo(() => visiblePanel(state().panel, tabs()));
  const shown = () => visible() !== null;
  const isOpen = (id: SurfaceId): boolean =>
    visible()?.tab === id || visible()?.below?.surface === id;

  const setPanel = (panel: PanelState, focused?: SurfaceId): void =>
    patch(focused ? { panel, focused } : { panel });

  const showSurface = (id: SurfaceId): void =>
    setPanel(selectTab(state().panel, id), id);
  const close = (): void => setPanel({ ...state().panel, open: false });
  const toggle = (): void => {
    if (shown()) close();
    else setPanel({ ...state().panel, open: true });
  };

  const focusedSurface = (): SurfaceId | null => {
    const now = visible();
    if (!now) return null;
    const { focused } = state();
    return focused !== null && isOpen(focused) ? focused : now.tab;
  };

  // ── Arrivals ───────────────────────────────────────────────────────────────

  /** Views that opened themselves into a panel already showing another, by thread. */
  const [marks, setMarks] = createSignal<ReadonlySet<string>>(new Set());
  const markKey = (id: SurfaceId): string => `${currentId()}:${id}`;

  // A view may open a shut panel once per claim, so a manual close is respected. Into an
  // open one it never moves the operator: its tab is marked instead.
  createEffect(
    () => {
      const conversation = currentId();
      return conversation === null
        ? []
        : arrivalClaims(surfaces, (key) =>
            claimAutoOpen(`${conversation}:${key}`),
          );
    },
    (claims) => {
      const [first, ...rest] = claims;
      if (!first) return;
      const opened = !shown();
      if (opened) showSurface(first);
      const waiting = opened ? rest : claims.filter((id) => !isOpen(id));
      if (waiting.length > 0)
        setMarks((held) => new Set([...held, ...waiting.map(markKey)]));
    },
  );
  createEffect(
    (): string[] => {
      const now = visible();
      if (!now) return [];
      const seen = [now.tab, ...(now.below ? [now.below.surface] : [])];
      return seen.map(markKey).filter((key) => marks().has(key));
    },
    (seen) => {
      if (seen.length > 0)
        setMarks((held) => new Set([...held].filter((k) => !seen.includes(k))));
    },
  );

  // ── The View ───────────────────────────────────────────────────────────────

  const viewState = (): ViewSurfaceState =>
    state().surfaces.view ?? DEFAULT_VIEW_SURFACE;
  const patchView = (next: Partial<ViewSurfaceState>): void =>
    patch({
      surfaces: { ...state().surfaces, view: { ...viewState(), ...next } },
    });
  const latestViewKey = (): string | null =>
    items().find((i) => i.isLatest)?.key ?? null;
  const selectView = (key: string): void =>
    patchView({ pinnedKey: key === latestViewKey() ? null : key });
  /** Step through the versions; a pin whose version is gone counts as the newest. */
  const step = (by: 1 | -1): void => {
    const list = items();
    const key = viewState().pinnedKey ?? latestViewKey();
    const at = list.findIndex((i) => i.key === key);
    const target = list[(at === -1 ? list.length - 1 : at) + by];
    if (target) selectView(target.key);
  };
  // Counted from the seen item's position, so a rewind that shrinks the list and a later
  // regrowth can't read as seen.
  const unseenCount = (): number => {
    const list = items();
    const seen = list.findIndex((i) => i.key === state().seen.view);
    return Math.max(0, list.length - (seen + 1));
  };
  createEffect(
    () =>
      isOpen("view") && viewState().pinnedKey === null
        ? (items().at(-1)?.key ?? null)
        : null,
    (latest) => {
      if (latest !== null && state().seen.view !== latest)
        patch({ seen: { ...state().seen, view: latest } });
    },
  );

  // ── Sub-agents ─────────────────────────────────────────────────────────────

  const [selectedAgent, selectAgent] = createSignal<string | null>(null);

  // ── Presentation and focus ─────────────────────────────────────────────────

  const resize = createPanelResize();
  let rowEl: HTMLDivElement | undefined;
  onSettled(() => (rowEl ? observeAvailableWidth(rowEl) : undefined));

  const [isDesktop, setIsDesktop] = createSignal(true);
  onSettled(() => {
    const mq = window.matchMedia("(min-width: 64rem)");
    const update = () => setIsDesktop(mq.matches);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  });
  const sheetOpen = () => shown() && (state().fullscreen || !isDesktop());

  let trigger: HTMLButtonElement | undefined;
  const closeSheet = (): void => {
    // On a narrow window the sheet is the panel, so leaving it closes the panel.
    patch({
      fullscreen: false,
      ...(isDesktop() ? {} : { panel: { ...state().panel, open: false } }),
    });
    trigger?.focus();
  };

  const [panelEl, setPanelEl] = createSignal<HTMLDivElement>();
  const hasFocus = (): boolean =>
    panelEl()?.contains(document.activeElement) ?? false;

  /** Flipping re-attaches the panel to the layout tree, and a browser drops focus when
   *  that happens to the focused element's ancestor. The loss lands after this call on
   *  the way in and a frame later on the way out, so it is put back twice. */
  const toggleFullscreen = (): void => {
    const held = hasFocus() ? (document.activeElement as HTMLElement) : null;
    patch({ fullscreen: !state().fullscreen });
    if (held === null) return;
    const restore = (): void => {
      if (!hasFocus()) (held.isConnected ? held : panelEl())?.focus();
    };
    restore();
    setTimeout(restore);
  };

  return {
    sending: source.sending,
    tasks: source.tasks,
    plan: source.plan,
    branch: source.branch,
    changes: source.changes,
    refetchChanges: source.refetchChanges,
    subagents: source.subagents,
    refetchSubagents: source.refetchSubagents,
    browser: source.browser,
    speaker: source.speaker,
    conversationId: currentId,
    items,
    commands,
    sources: inventory,

    viewState,
    unseenCount,
    selectView,
    openViewTo: (key) => {
      selectView(key);
      showSurface("view");
    },
    requestTab: (tab) => patchView({ activeTab: tab }),
    pinPrev: () => step(-1),
    pinNext: () => step(1),
    toggleKeeper: (item) => {
      if (item.snapshot)
        void source.toggleSnapshotKeeper(
          item.snapshot.snapshotId,
          !item.keeper,
        );
    },

    state,
    patch,
    tabs,
    available,
    visible,
    isOpen,
    needsOperator: (id) => surfaces[id].needsOperator(),
    arrived: (id) => marks().has(markKey(id)),
    showSurface,
    toggleSurface: (id) => (isOpen(id) ? close() : showSurface(id)),
    showBelow: (id) =>
      setPanel(
        pinBelow(
          { ...state().panel, tab: visible()?.tab ?? state().panel.tab },
          id,
          tabs().find((other) => other !== id),
        ),
        id,
      ),
    closeBelow: () => setPanel(unpin(state().panel)),
    resizeBelow: (ratio) => setPanel(resizeBelow(state().panel, ratio)),
    focusedSurface,
    setFocusedSurface: (id) => {
      if (state().focused !== id) patch({ focused: id });
    },
    selectedAgent,
    selectAgent,
    openAgent: (id) => {
      selectAgent(id);
      showSurface("agents");
    },
    toggle,
    close,
    shown,
    asideOpen: () => shown() && !sheetOpen(),
    sheetOpen,
    toggleFullscreen,
    closeSheet,
    ...resize,
    hasFocus,
    focusPanel: () => panelEl()?.focus(),
    focusTrigger: () => trigger?.focus(),
    panelRef: setPanelEl,
    rowRef: (el) => {
      rowEl = el;
    },
    triggerRef: (el) => {
      trigger = el;
    },
  };
}
