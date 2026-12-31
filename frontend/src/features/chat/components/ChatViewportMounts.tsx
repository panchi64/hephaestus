import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, ConstructionReveal, ResizeHandle, Reveal, cx } from "~/ui";
import type { ChatViewport } from "../useChatViewport";
import { surfaceSpec } from "../viewport/surfaces";
import { resetPanelWidth, widthLimits } from "../viewport/viewportWidth";
import { ViewportHost } from "./ViewportHost";

/**
 * Where the side panel sits: a resizable aside above `lg`, or covering the screen below it
 * and in full screen.
 *
 * The host mounts once and only its box changes, so going full screen never reloads a live
 * preview or drops a scroll position. That also rules out a `Portal`, which would move the
 * node.
 */
export function ChatViewportMounts(props: {
  viewport: ChatViewport;
  /** Under the views: an ask the panel would otherwise cover. */
  foot?: JSX.Element;
}): JSX.Element {
  const sheet = () => props.viewport.sheetOpen();
  const sheetTitle = (): string => {
    const focused = props.viewport.focusedSurface();
    return focused === null ? "Side panel" : surfaceSpec(focused).label;
  };
  return (
    <>
      {/* Outside the construction reveal, whose marks are measured off the panel itself.
          `divider="hover"` because that frame already draws the edge at rest. */}
      <Reveal when={props.viewport.asideOpen()} class="flex h-full shrink-0">
        <ResizeHandle
          aria-label="Resize side panel"
          divider="hover"
          value={Math.round(props.viewport.liveWidth())}
          min={widthLimits().min}
          max={widthLimits().max}
          onResize={props.viewport.onResize}
          onResizeEnd={props.viewport.onResizeEnd}
          onReset={resetPanelWidth}
        />
      </Reveal>

      {/* The presentation is on a wrapper because the reveal's own is `relative`, and `cx`
          joins classes without resolving a conflict. The wrapper also makes the sheet
          opaque: the frame's glass has a padding ring the transcript would show through.
          Over the plugin windows, and under the rail that opens over a narrow page. */}
      <div class={cx(sheet() ? "fixed inset-0 z-[46] bg-bg" : "contents")}>
        <ConstructionReveal
          when={props.viewport.shown()}
          class="h-full shrink-0"
          contentClass="h-full"
        >
          <div
            role={sheet() ? "dialog" : undefined}
            aria-modal={sheet() ? "true" : undefined}
            aria-labelledby={sheet() ? "view-sheet-title" : undefined}
            style={
              sheet() ? undefined : { width: `${props.viewport.liveWidth()}px` }
            }
            // Reduced motion gives every element a brief transition, and a width passing
            // through several values in one frame sets the size observers in here looping.
            class={cx(
              "flex h-full min-w-0 flex-col transition-none",
              sheet() ? "w-full" : "shrink-0",
            )}
          >
            <Show when={sheet()}>
              <header class="flex shrink-0 items-center gap-3 px-3 py-2">
                <Button
                  variant="ghost"
                  size="sm"
                  leading="chevron-left"
                  onClick={props.viewport.closeSheet}
                >
                  Back to the thread
                </Button>
                <span id="view-sheet-title" class="sr-only">
                  {sheetTitle()}
                </span>
              </header>
            </Show>
            {/* What "focus is in the panel" means to the key bindings. */}
            <div
              ref={props.viewport.panelRef}
              tabindex={-1}
              class="min-h-0 flex-1 outline-none focus-visible:outline-1 focus-visible:outline-bright"
            >
              <ViewportHost viewport={props.viewport} />
            </div>
            <div class="scrollbar-thin max-h-1/2 shrink-0 overflow-y-auto">
              {props.foot}
            </div>
          </div>
        </ConstructionReveal>
      </div>
    </>
  );
}
