import { createEffect, Loading, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useLocation } from "@solidjs/router";
import {
  ErrorBoundary,
  LoadingText,
  NotConnectedOverlay,
  ResizeHandle,
  cx,
} from "~/ui";
import { useKeymap } from "~/lib/keymap";
import { useSession } from "~/lib/stores/session";
import {
  startNotifications,
  stopNotifications,
} from "~/lib/stores/notifications";
import { loadBuiltinPluginSwitches } from "~/features/plugins";
import {
  PinDialogHost,
  useRelockTimer,
  useToastLock,
} from "~/features/private";
import { useAmbientSignals } from "./ambient/useAmbientSignals";
import { PluginWindowLayer } from "./plugin-windows";
import {
  COLLAPSED_WIDTH,
  Sidebar,
  closeRailOverPage,
  persistRailWidth,
  railCollapsed,
  railNarrow,
  railOverPage,
  railWidth,
  resizeRail,
  toggleRailCollapsed,
  useNarrowRail,
} from "./sidebar";
import { isConnectedRoute, isFlushRoute } from "./nav";
import { SettingsDialog, useSettingsRoute } from "./settings-dialog";

/** The authenticated app chrome: the rail and the routed content region. */
export function AppShell(props: { children: JSX.Element }): JSX.Element {
  const location = useLocation();
  const connected = () => isConnectedRoute(location.pathname);
  const session = useSession();
  let rail: HTMLElement | undefined;
  const overPage = useNarrowRail(() => rail);
  const settings = useSettingsRoute();
  useKeymap(() => [
    { combo: "mod+b", surface: () => rail, run: toggleRailCollapsed },
    // `?` is Shift+/ on most layouts, so both spellings are bound.
    { combo: "?", run: () => settings.show("keyboard") },
    { combo: "shift+?", run: () => settings.show("keyboard") },
  ]);
  useAmbientSignals();
  useRelockTimer(() => session.isAuthenticated);
  useToastLock();

  // The feed lives as long as the session, so no state survives a lock.
  createEffect(
    () => session.isAuthenticated,
    (authenticated) => {
      if (!authenticated) {
        stopNotifications();
        return;
      }
      startNotifications();
      // Until this answers every built-in plugin reads as on; a failed read leaves it so.
      void loadBuiltinPluginSwitches().catch(() => undefined);
    },
  );
  onSettled(() => stopNotifications);
  return (
    // No fill: the ambient field (§11.1) paints under the whole shell.
    <div class="flex h-screen overflow-hidden text-text">
      <Show when={railOverPage()}>
        <div
          class="heph-fade-in fixed inset-0 z-50 bg-bg/80"
          aria-hidden="true"
          {...overPage.backdrop}
        />
      </Show>
      {/* The one rail, in the page's row or lying over it: it holds the thread list's
          polling and shortcuts, so it never remounts. Its list owns the scroll. */}
      <aside
        ref={(el) => {
          rail = el;
        }}
        class={cx(
          "shrink-0 overflow-hidden outline-none",
          railOverPage() &&
            "fixed inset-y-0 left-0 z-50 max-w-[calc(100vw-48px)] bg-bg shadow-2",
        )}
        style={{ width: `${railWidth()}px` }}
        role={railOverPage() ? "dialog" : undefined}
        aria-modal={railOverPage() ? "true" : undefined}
        aria-label={railOverPage() ? "Navigation" : undefined}
        tabindex={railOverPage() ? -1 : undefined}
        // A link to the page already on screen changes no route, and still closes it.
        onClick={(e) => {
          if ((e.target as Element).closest("a[href]")) closeRailOverPage();
        }}
      >
        <Sidebar />
      </aside>
      <Show when={railOverPage()}>
        <div
          class="shrink-0"
          style={{ width: `${COLLAPSED_WIDTH}px` }}
          aria-hidden="true"
        />
      </Show>
      <Show
        when={!railCollapsed() && !railNarrow()}
        // One width, so nothing to drag: only the hairline is drawn.
        fallback={<div class="w-px shrink-0 bg-line" />}
      >
        <ResizeHandle
          aria-label="Resize navigation rail"
          onResize={resizeRail}
          onResizeEnd={persistRailWidth}
        />
      </Show>

      {/* No top bar: notifications, plugin windows and the offline flag are in the
          rail's footer. */}
      <div class="relative flex min-w-0 flex-1 flex-col">
        {/* No z-index: a stacking context here risks making this a backdrop root
            in some engines, which would leave the glass surfaces inside it
            blurring nothing (see the note on `.heph-glass`). */}
        <div class="relative min-h-0 flex-1">
          {/* Scopes a loading or throwing screen to the content region, so the rail
              stays. The path is the reset key: leaving a broken screen clears it. */}
          <main
            class={cx(
              "scrollbar-thin h-full overflow-y-auto px-6",
              // A self-framing screen (`isFlushRoute`) draws to the edges, and keeps
              // 12px so its title clears the window's.
              isFlushRoute(location.pathname) ? "pt-3 pb-0" : "py-6",
            )}
          >
            <ErrorBoundary resetKey={() => location.pathname}>
              <Loading
                on={location.pathname}
                fallback={<LoadingText label="Loading" />}
              >
                {props.children}
              </Loading>
            </ErrorBoundary>
          </main>
          <Show when={!connected()}>
            <NotConnectedOverlay />
          </Show>
        </div>
      </div>

      {/* On every route, so `?settings=…` opens it over any of them. */}
      <SettingsDialog />
      {/* App-lifetime like the dialog: a window the operator opened stays up across
          every route change, so a game keeps going while they move around. */}
      <PluginWindowLayer />
      {/* Any surface that meets a locked private thread asks through this one prompt. */}
      <PinDialogHost />
    </div>
  );
}
