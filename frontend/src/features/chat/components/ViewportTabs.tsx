import { createMemo, createSignal, onSettled, Show } from "solid-js";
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

/** The element a view is drawn in, which its tab points at. */
export const surfacePanelId = (id: SurfaceId): string => `viewport-${id}`;

/** What a labelled tab needs on average, and what the strip's own controls take. */
const LABELLED_TAB = 104;
const CONTROLS = 80;
/** What a full strip of marks takes beyond the figure it replaces. */
const MARKS = 60;

/**
 * The side panel's views, named. A tab carries its view's figure and a square when
 * something in it waits on the operator, so the strip answers "what is here, and what
 * wants me" without opening anything.
 *
 * Where the labels don't fit, the unselected tabs keep their glyph and figure and name
 * themselves on hover; the strip never wraps or drops a tab.
 */
export function ViewportTabs(props: { viewport: ChatViewport }): JSX.Element {
  const vp = () => props.viewport;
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
  const spare = createMemo(
    () => width() - vp().tabs().length * LABELLED_TAB - CONTROLS,
  );
  const labelled = createMemo(() => spare() >= 0);
  const roomForMarks = createMemo(() => spare() >= MARKS);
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
            named={labelled() || selected() === id}
            marked={roomForMarks()}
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
      ref={strip}
      data-strip=""
      class="flex h-[calc(var(--strip-h)-6px)] shrink-0 flex-col justify-center border-b border-line-strong"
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
        aria-label="Side panel views"
        class="px-2"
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
  named: boolean;
  /** There is room for one mark per item in place of the figure. */
  marked: boolean;
}): JSX.Element {
  const spec = () => surfaceSpec(props.id);
  const count = createMemo(() => SURFACE_COUNT[props.id](props.viewport));
  const face = (): JSX.Element => (
    <span class="flex items-center gap-1.5">
      <Icon name={spec().icon} size={14} class="shrink-0" />
      <Show when={props.named}>{spec().label}</Show>
      <Show when={count()}>
        {(figure) => (
          <Show
            when={props.marked ? figure().ticks : undefined}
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
      <Show
        when={
          props.viewport.needsOperator(props.id) ||
          props.viewport.arrived(props.id)
        }
      >
        <span
          aria-hidden="true"
          class={cx(
            "size-1.5 shrink-0",
            props.viewport.needsOperator(props.id) ? "bg-warn" : "bg-bright",
          )}
        />
      </Show>
    </span>
  );
  return (
    <Show when={!props.named} fallback={face()}>
      <Tooltip label={spec().label} side="bottom">
        {face()}
      </Tooltip>
    </Show>
  );
}
