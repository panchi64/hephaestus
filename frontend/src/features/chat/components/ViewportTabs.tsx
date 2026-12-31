import {
  createMemo,
  createSignal,
  onSettled,
  Show,
  type Accessor,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  ContextMenu,
  createContextMenu,
  cx,
  Icon,
  Tabs,
  Text,
  TickStrip,
  Tooltip,
  type MenuItem,
  type TabItem,
} from "~/ui";
import type { ChatViewport } from "../useChatViewport";
import { SURFACE_COUNT } from "../viewport/surfaceRenderers";
import { isSurfaceId, surfaceSpec, type SurfaceId } from "../viewport/surfaces";
import {
  figuresShown,
  isTight,
  tabDetail,
  type TabDetail,
  type TabFace,
} from "../viewport/tabLayout";

/** The element a view is drawn in, which its tab points at. */
export const surfacePanelId = (id: SurfaceId): string => `viewport-${id}`;

/** The strip's own padding and its two buttons. */
const CONTROLS = 80;

const marked = (viewport: ChatViewport, id: SurfaceId): boolean =>
  viewport.needsOperator(id) || viewport.arrived(id);

/** How much the tabs say at the strip's measured width. Held by the host, since the pane
 *  bar names the view when its tab no longer can. */
export function createTabDetail(viewport: () => ChatViewport): {
  detail: Accessor<TabDetail>;
  /** The views whose tab has room for its figure. */
  figured: Accessor<ReadonlySet<SurfaceId>>;
  stripRef: (el: HTMLDivElement) => void;
} {
  let strip: HTMLDivElement | undefined;
  const [width, setWidth] = createSignal(Infinity);
  onSettled(() => {
    if (!strip) return;
    const observer = new ResizeObserver(([entry]) =>
      setWidth(entry.contentRect.width),
    );
    observer.observe(strip);
    return () => observer.disconnect();
  });
  const faces = createMemo(() => {
    const vp = viewport();
    return vp.tabs().map((id): TabFace => {
      const count = SURFACE_COUNT[id](vp);
      return {
        label: surfaceSpec(id).label,
        figure: count?.text,
        failed: count?.failed,
        ticks: count?.ticks?.length,
        marked: marked(vp, id),
        selected: vp.visible()?.tab === id,
      };
    });
  });
  const detail = createMemo(() => tabDetail(faces(), width() - CONTROLS));
  const figured = createMemo(() => {
    const shown = figuresShown(faces(), detail(), width() - CONTROLS);
    return new Set(
      viewport()
        .tabs()
        .filter((_, i) => shown[i]),
    );
  });
  return {
    detail,
    figured,
    stripRef: (el) => {
      strip = el;
    },
  };
}

/** Every tab at every width: where names don't fit, a tab names itself on hover. */
export function ViewportTabs(props: {
  viewport: ChatViewport;
  detail: TabDetail;
  figured: ReadonlySet<SurfaceId>;
  stripRef: (el: HTMLDivElement) => void;
}): JSX.Element {
  const vp = () => props.viewport;
  const selected = (): SurfaceId | null => vp().visible()?.tab ?? null;

  const items = createMemo<TabItem[]>(() =>
    vp()
      .tabs()
      .map((id) => ({
        value: id,
        label: (
          <TabLabel
            id={id}
            viewport={props.viewport}
            detail={props.detail}
            figured={props.figured.has(id)}
            selected={selected() === id}
          />
        ),
        name: accessibleName(vp(), id),
        panelId: surfacePanelId(id),
      })),
  );

  const menu = createContextMenu();
  const menuItems = (id: SurfaceId): MenuItem[] => [
    {
      label: "Show below",
      icon: "layers",
      disabled:
        !vp().roomForTwo() ||
        vp().visible()?.below?.surface === id ||
        vp().tabs().length < 2,
      hint: vp().roomForTwo()
        ? "There is no other view to show above it."
        : "The panel is too short for two views.",
      onSelect: () => vp().showBelow(id),
    },
    {
      label: vp().state().fullscreen ? "Exit full screen" : "Full screen",
      icon: "grid",
      onSelect: vp().toggleFullscreen,
    },
    {
      label: "Close panel",
      icon: "panel-right",
      separated: true,
      onSelect: () => closePanel(vp()),
    },
  ];

  return (
    // Less the 6px the panel's frame sits in from the window, so its rule meets the title's.
    <div
      ref={(el) => props.stripRef(el)}
      data-strip=""
      class="flex h-[calc(var(--strip-h)-6px)] shrink-0 flex-col border-b border-line-strong"
    >
      <ContextMenu
        api={menu}
        items={() => {
          const id = menu.openKey();
          return isSurfaceId(id) ? menuItems(id) : [];
        }}
      />
      <Tabs
        dense
        tight={isTight(props.detail)}
        aria-label="Side panel views"
        class="min-h-0 flex-1 px-2"
        items={items()}
        value={selected() ?? ""}
        onChange={(value) => {
          if (isSurfaceId(value)) vp().showSurface(value);
        }}
        onContextMenu={(value, e) => menu.openAt(e, value)}
        trailing={
          <div class="flex items-center">
            <Button
              variant="ghost"
              size="sm"
              leading="more"
              aria-label="Panel actions"
              {...menu.triggerProps(selected() ?? undefined)}
            />
            <Tooltip label="Close panel" side="bottom">
              <Button
                variant="ghost"
                size="sm"
                leading="close"
                aria-label="Close panel"
                onClick={() => closePanel(vp())}
              />
            </Tooltip>
          </div>
        }
      />
    </div>
  );
}

/** Closing removes the element that held focus, so it goes to the panel's own button. */
function closePanel(viewport: ChatViewport): void {
  if (viewport.sheetOpen()) {
    viewport.closeSheet();
    return;
  }
  viewport.close();
  viewport.focusTrigger();
}

function accessibleName(viewport: ChatViewport, id: SurfaceId): string {
  return [
    surfaceSpec(id).label,
    SURFACE_COUNT[id](viewport)?.spoken,
    viewport.needsOperator(id) && "waiting for you",
    viewport.arrived(id) && "new",
  ]
    .filter(Boolean)
    .join(", ");
}

function TabLabel(props: {
  id: SurfaceId;
  viewport: ChatViewport;
  detail: TabDetail;
  figured: boolean;
  selected: boolean;
}): JSX.Element {
  const spec = () => surfaceSpec(props.id);
  const count = createMemo(() => SURFACE_COUNT[props.id](props.viewport));
  const named = (): boolean =>
    props.detail === "ticks" ||
    props.detail === "names" ||
    (props.selected && props.detail !== "glyphs");
  const tight = (): boolean => isTight(props.detail);
  /** The square's colour. A failure shows as one only where its figure has no room. */
  const mark = (): string | undefined =>
    props.viewport.needsOperator(props.id)
      ? "bg-warn"
      : !props.figured && count()?.failed
        ? "bg-alert"
        : props.viewport.arrived(props.id)
          ? "bg-bright"
          : undefined;
  const face = (): JSX.Element => (
    <span class="relative flex items-center gap-1.5">
      <Icon name={spec().icon} size={14} class="shrink-0" />
      <Show when={named()}>{spec().label}</Show>
      <Show when={props.figured ? count() : undefined}>
        {(figure) => (
          <Show
            when={props.detail === "ticks" ? figure().ticks : undefined}
            fallback={
              <Text
                variant="micro"
                tone={figure().failed ? "alert" : "dim"}
                class="tabular-nums"
              >
                {figure().text}
              </Text>
            }
          >
            {(ticks) => (
              <TickStrip
                shape="square"
                ticks={ticks()}
                aria-label={figure().spoken}
              />
            )}
          </Show>
        )}
      </Show>
      <Show when={mark()}>
        {(colour) => (
          <span
            aria-hidden="true"
            class={cx(
              "size-1.5 shrink-0",
              colour(),
              // Over the glyph's corner, where `tabWidth` gives it no room of its own.
              tight() && "absolute -top-1 left-2",
            )}
          />
        )}
      </Show>
    </span>
  );
  return (
    <Show when={!named()} fallback={face()}>
      <Tooltip label={spec().label} side="bottom">
        {face()}
      </Tooltip>
    </Show>
  );
}
