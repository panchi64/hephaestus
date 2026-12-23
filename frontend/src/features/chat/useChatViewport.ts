/**
 * Binds the side panel's rules (`viewport/panel.ts`) to the open thread's data and
 * persisted state. The width is shared by every thread; all other state is per conversation.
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
  ROOM_FOR_TWO,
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
import { arrivals, createSurfaceSources } from "./viewport/surfaceSources";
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

export interface ViewportSource {
  messages: ChatMessage[];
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
  commands: Accessor<HostCommand[]>;
  sources: Accessor<SourceInventory>;
}

interface ViewControls {
  viewState: () => ViewSurfaceState;
  /** View items minted since the operator last saw the View. */
  unseenCount: () => number;
  /** Pin a version; picking the newest goes back to following it. */
  selectView: (key: string) => void;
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
  /** Null when the panel is shut. */
  visible: Accessor<VisiblePanel | null>;
  isOpen: (id: SurfaceId) => boolean;
  needsOperator: (id: SurfaceId) => boolean;
  /** Whether a view got something new while another was on screen. */
  arrived: (id: SurfaceId) => boolean;
  /** Opens the panel if it is shut. */
  showSurface: (id: SurfaceId) => void;
  /** The same, but closes the panel when that view is already on screen. */
  toggleSurface: (id: SurfaceId) => void;
  showBelow: (id: SurfaceId) => void;
  closeBelow: () => void;
  resizeBelow: (ratio: number) => void;
  /** Whether the panel is tall enough for a second view. */
  roomForTwo: Accessor<boolean>;
  /** The height the views share, as the panel measures it. */
  setBodyHeight: (px: number) => void;
  /** The view the operator is working in; view-scoped key bindings gate on it. */
  focusedSurface: Accessor<SurfaceId | null>;
  setFocusedSurface: (id: SurfaceId) => void;
  /** Null shows the roster. */
  selectedAgent: Accessor<string | null>;
  selectAgent: (id: string | null) => void;
  openAgent: (id: string) => void;
  toggle: () => void;
  close: () => void;
  shown: () => boolean;
  asideOpen: () => boolean;
  /** Covering the screen: below `lg`, or in full screen at any width. */
  sheetOpen: () => boolean;
  toggleFullscreen: () => void;
  /** Leave the sheet and give focus back to the panel's button. */
  closeSheet: () => void;
  liveWidth: () => number;
  onResize: (dx: number) => void;
  onResizeEnd: () => void;
  /** Gates the panel's key bindings. */
  hasFocus: () => boolean;
  focusPanel: () => void;
  focusTrigger: () => void;
  panelRef: (el: HTMLDivElement) => void;
  /** The row the conversation and the panel share their width in. */
  rowRef: (el: HTMLDivElement) => void;
  triggerRef: (el: HTMLButtonElement) => void;
}

const onScreen = (panel: VisiblePanel | null, id: SurfaceId): boolean =>
  panel?.tab === id || panel?.below?.surface === id;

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

  // Room is assumed until the panel is first measured.
  const [bodyHeight, setBodyHeight] = createSignal(Infinity);
  const roomForTwo = createMemo(() => bodyHeight() >= ROOM_FOR_TWO);
  const visible = createMemo(() =>
    visiblePanel(
      state().panel,
      tabs(),
      roomForTwo() ? undefined : { focused: state().focused },
    ),
  );
  const shown = () => visible() !== null;
  const isOpen = (id: SurfaceId): boolean => onScreen(visible(), id);

  const setPanel = (panel: PanelState, focused?: SurfaceId): void =>
    patch(focused ? { panel, focused } : { panel });

  const showSurface = (id: SurfaceId): void =>
    setPanel(selectTab(state().panel, id), id);
  const close = (): void => setPanel({ ...state().panel, open: false });
  const toggle = (): void => {
    // With nothing to show, an open panel would lie in wait for the first view to arrive.
    if (shown() || tabs().length === 0) close();
    else setPanel({ ...state().panel, open: true });
  };

  const focusedSurface = (): SurfaceId | null => {
    const now = visible();
    if (!now) return null;
    const { focused } = state();
    return focused !== null && isOpen(focused) ? focused : now.tab;
  };

  /** Views that opened themselves into a panel already showing another, by thread. */
  const [marks, setMarks] = createSignal<ReadonlySet<string>>(new Set());
  const markKey = (thread: string | null, id: SurfaceId): string =>
    `${thread}:${id}`;

  // A view may open a shut panel once per claim, so a manual close is respected. Into an
  // open one it never moves the operator: its tab is marked instead.
  createEffect(
    () => ({
      thread: currentId(),
      arriving: arrivals(surfaces),
      visible: visible(),
      panel: state().panel,
    }),
    ({ thread, arriving, visible, panel }) => {
      if (thread === null) return;
      const claims = arriving
        .filter(({ key }) => claimAutoOpen(`${thread}:${key}`))
        .map(({ id }) => id);
      const [first, ...rest] = claims;
      if (!first) return;
      if (!visible)
        patch({ panel: selectTab(panel, first), focused: first }, thread);
      const waiting = visible
        ? claims.filter((id) => !onScreen(visible, id))
        : rest;
      if (waiting.length > 0)
        setMarks(
          (held) =>
            new Set([...held, ...waiting.map((id) => markKey(thread, id))]),
        );
    },
  );
  createEffect(
    (): string[] => {
      const now = visible();
      if (!now) return [];
      const seen = [now.tab, ...(now.below ? [now.below.surface] : [])];
      const thread = currentId();
      return seen
        .map((id) => markKey(thread, id))
        .filter((key) => marks().has(key));
    },
    (seen) => {
      if (seen.length > 0)
        setMarks((held) => new Set([...held].filter((k) => !seen.includes(k))));
    },
  );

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
    () => {
      const { seen } = state();
      const latest = items().at(-1)?.key;
      const following = isOpen("view") && viewState().pinnedKey === null;
      return following && latest !== undefined && seen.view !== latest
        ? { thread: currentId() ?? "new", seen: { ...seen, view: latest } }
        : null;
    },
    (read) => {
      if (read) patch({ seen: read.seen }, read.thread);
    },
  );

  const [selectedAgent, selectAgent] = createSignal<string | null>(null);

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

  /** Flipping re-attaches the panel, which drops focus: immediately on the way in and a
   *  frame later on the way out, so restore it twice. */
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
    arrived: (id) => marks().has(markKey(currentId(), id)),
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
    roomForTwo,
    setBodyHeight: (px) => void setBodyHeight(px),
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
