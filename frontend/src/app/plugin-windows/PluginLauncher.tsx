import { createEffect, createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { fetchPluginWindows } from "~/features/plugins/windows";
import { createSettled } from "~/lib/settled";
import { Icon, Menu, RAIL_ICON_BUTTON_CLASS, StatusCell } from "~/ui";
import { pluginWindows, windowActions } from "~/lib/stores/pluginWindows";
import { closeRailOverPage } from "../sidebar/railShape";

/** The rail's launcher for every window the live plugins offer: a cell of the footer
 *  strip, or a square of the collapsed rail. The list is read again whenever the menu
 *  is opened or a window opens, so a plugin written a moment ago is in it. */
export function PluginLauncher(props: {
  variant: "cell" | "square";
}): JSX.Element {
  const [revision, setRevision] = createSignal(0);
  const refresh = (): void => {
    setRevision((n) => n + 1);
  };
  const listing = createSettled(
    createMemo(() => {
      revision();
      return fetchPluginWindows();
    }),
  );
  const windows = () => listing.value() ?? [];
  createEffect(
    () => pluginWindows().length,
    () => refresh(),
    { defer: true },
  );

  return (
    <Show when={windows().length > 0}>
      <Menu
        trigger={
          <span aria-label="Plugin windows" onPointerDown={refresh}>
            <Show
              when={props.variant === "cell"}
              fallback={
                <span class={RAIL_ICON_BUTTON_CLASS}>
                  <Icon name="grid" size={16} />
                </span>
              }
            >
              <StatusCell>
                <Icon name="grid" size={16} />
              </StatusCell>
            </Show>
          </span>
        }
        items={windows().map((spec) => ({
          label: spec.title,
          icon: "plug",
          onSelect: () => {
            windowActions.open(spec, {
              width: window.innerWidth,
              height: window.innerHeight,
            });
            closeRailOverPage();
          },
        }))}
      />
    </Show>
  );
}
