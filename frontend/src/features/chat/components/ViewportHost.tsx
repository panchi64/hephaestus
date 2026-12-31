import { createMemo, createSignal, For, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx, ResizeHandle } from "~/ui";
import type { ChatViewport } from "../useChatViewport";
import { clampRatio } from "../viewport/panel";
import { SURFACE_META, SURFACE_RENDERERS } from "../viewport/surfaceRenderers";
import type { SurfaceId } from "../viewport/surfaces";
import { PaneFrame } from "./PaneFrame";
import { createTabDetail, surfacePanelId, ViewportTabs } from "./ViewportTabs";

/**
 * The side panel's contents: the tabs, the selected view, and the one pinned below it.
 *
 * Every view that has been on screen stays mounted, as a sibling in one box, and only its
 * place in that box changes. So switching tabs, or moving a view between the top and the
 * bottom, never reloads a live preview or loses a scroll position. A view mounts on its
 * first visit, since most are never opened.
 */
export function ViewportHost(props: { viewport: ChatViewport }): JSX.Element {
  const vp = () => props.viewport;
  let body: HTMLDivElement | undefined;
  onSettled(() => {
    if (!body) return;
    const observer = new ResizeObserver(([entry]) =>
      vp().setBodyHeight(entry.contentRect.height),
    );
    observer.observe(body);
    return () => observer.disconnect();
  });

  const tabs = createTabDetail(vp);
  const tab = () => vp().visible()?.tab;
  const below = () => vp().visible()?.below ?? null;

  const mounted = createMemo<{ thread: string | null; ids: SurfaceId[] }>(
    (prev) => {
      const thread = vp().conversationId();
      const kept = prev?.thread === thread ? prev.ids : [];
      const shown = [tab(), below()?.surface].filter(
        (id): id is SurfaceId => id !== undefined,
      );
      return {
        thread,
        ids: vp()
          .tabs()
          .filter((id) => kept.includes(id) || shown.includes(id)),
      };
    },
  );

  // Held here while the divider moves, so a drag writes storage once, when it settles.
  const [drag, setDrag] = createSignal<number | null>(null);
  let live: number | null = null;
  const ratio = () => drag() ?? below()?.ratio ?? 0;
  const top = () => `${(1 - ratio()) * 100}%`;

  return (
    <div class="flex h-full min-h-0 flex-col">
      <ViewportTabs
        viewport={props.viewport}
        detail={tabs.detail()}
        figured={tabs.figured()}
        stripRef={tabs.stripRef}
      />
      <div ref={body} class="relative min-h-0 flex-1">
        <For each={mounted().ids}>
          {(id) => {
            const isBelow = () => below()?.surface === id;
            const isShown = () => tab() === id || isBelow();
            return (
              <div
                id={surfacePanelId(id)}
                role="tabpanel"
                aria-labelledby={`${surfacePanelId(id)}-tab`}
                class={cx(
                  "absolute inset-x-0 flex",
                  !isShown() && "invisible",
                  isBelow() && "border-t border-line",
                )}
                inert={!isShown()}
                style={
                  isBelow()
                    ? { top: top(), bottom: "0" }
                    : { top: "0", bottom: `${ratio() * 100}%` }
                }
                onFocusIn={() => vp().setFocusedSurface(id)}
              >
                <PaneFrame
                  id={id}
                  named={isBelow() || tabs.detail() === "glyphs"}
                  onClose={
                    isBelow()
                      ? () => {
                          vp().closeBelow();
                          vp().focusPanel();
                        }
                      : undefined
                  }
                  meta={SURFACE_META[id]?.(vp())}
                >
                  {SURFACE_RENDERERS[id](vp())}
                </PaneFrame>
              </div>
            );
          }}
        </For>
        <Show when={below()}>
          <div class="absolute inset-x-0 -mt-1" style={{ top: top() }}>
            <ResizeHandle
              aria-label="Resize the two views"
              orientation="horizontal"
              divider="hover"
              value={Math.round(ratio() * 100)}
              min={20}
              max={80}
              onResize={(dy) => {
                if (!body) return;
                live = clampRatio((live ?? ratio()) - dy / body.clientHeight);
                setDrag(live);
              }}
              onResizeEnd={() => {
                if (live !== null) vp().resizeBelow(live);
                live = null;
                setDrag(null);
              }}
            />
          </div>
        </Show>
      </div>
    </div>
  );
}
