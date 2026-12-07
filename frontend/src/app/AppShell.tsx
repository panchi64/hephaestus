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
import { PinDialogHost, useRelockTimer } from "~/features/private";
import { useAmbientSignals } from "./ambient/useAmbientSignals";
import { PluginWindowLayer } from "./plugin-windows";
import {
  Sidebar,
  railCollapsed,
  toggleRailCollapsed,
  useSidebarWidth,
} from "./sidebar";
import { isConnectedRoute, isFlushRoute } from "./nav";
import { SettingsDialog, useSettingsRoute } from "./settings-dialog";

/** The authenticated app chrome: sidebar rail + top status bar + the routed
 *  content region. Composed entirely from ~/ui. */
export function AppShell(props: { children: JSX.Element }): JSX.Element {
  const location = useLocation();
  const connected = () => isConnectedRoute(location.pathname);
  const session = useSession();
  const rail = useSidebarWidth();
  const settings = useSettingsRoute();
  useKeymap(() => [
    { combo: "mod+b", run: toggleRailCollapsed },
    // `?` is Shift+/ on most layouts, so both spellings are bound.
    { combo: "?", run: () => settings.show("keyboard") },
    { combo: "shift+?", run: () => settings.show("keyboard") },
  ]);
  useAmbientSignals();
  useRelockTimer(() => session.isAuthenticated);

  // The notification feed is app-lifetime, not per-route: subscribe once the
  // workspace is authenticated (the same signal the auth guard gates on) and
  // tear down on logout/lock so no state survives to the next session.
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
      {/* The rail is drag-sized; the handle draws the hairline that used to be
          the aside's right border. */}
      {/* `overflow-hidden`, not `overflow-y-auto`: the rail's own body — the
          thread list — owns the scroll now, so a scrollbar here would be a
          second one around it. */}
      <aside
        class="shrink-0 overflow-hidden"
        style={{ width: `${rail.width()}px` }}
      >
        <Sidebar />
      </aside>
      <Show
        when={!railCollapsed()}
        // The folded rail has one width, so only the hairline is drawn.
        fallback={<div class="w-px shrink-0 bg-line" />}
      >
        <ResizeHandle
          aria-label="Resize navigation rail"
          onResize={rail.resize}
          onResizeEnd={rail.persist}
        />
      </Show>

      {/* No top bar: the content region runs to the window's top edge, and what the
          bar held (notifications, plugin windows, the offline flag) is in the rail's
          footer. */}
      <div class="relative flex min-w-0 flex-1 flex-col">
        {/* The registration marks moved off the shell and onto `PageHeader`
            (§9). Framing the content region put two crosses just above the page
            and two in the bottom corners of the screen — bracketing the window
            rather than anything in it. They now frame the header row, which is
            an actual object. */}
        {/* No z-index: a stacking context here risks making this a backdrop root
            in some engines, which would leave the glass surfaces inside it
            blurring nothing (see the note on `.heph-glass`). */}
        <div class="relative min-h-0 flex-1">
          {/* Scopes a loading *or throwing* screen to the content region;
              without them the root blanks the shell too, taking the rail and
              the status bar with it. The path is the reset key, so navigating
              away from a broken screen clears the error. */}
          <main
            class={cx(
              "scrollbar-thin h-full overflow-y-auto px-6",
              // The top and bottom insets are the ones a self-framing screen takes
              // back — see `isFlushRoute`; it keeps 12px so its title clears the
              // window's edge. Everything else keeps the even margin its registration
              // marks are drawn against.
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

      {/* Mounted once, here, and reading its own open state from the URL. It
          portals to the body, so where it sits in this tree decides nothing
          about where it paints — only that it exists on every route, which is
          what lets `?settings=…` open it over any of them. */}
      <SettingsDialog />
      {/* App-lifetime like the dialog: a window the operator opened stays up across
          every route change, so a game keeps going while they move around. */}
      <PluginWindowLayer />
      {/* Any surface that meets a locked private thread asks through this one prompt. */}
      <PinDialogHost />
    </div>
  );
}
