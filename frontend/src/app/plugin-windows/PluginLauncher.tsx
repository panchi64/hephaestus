import { createEffect, createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { fetchPluginWindows } from "~/features/plugins/windows";
import { createSettled } from "~/lib/settled";
import { Icon, Menu, StatusCell } from "~/ui";
import { pluginWindows, windowActions } from "~/lib/stores/pluginWindows";

/** The station bar's launcher for every window the live plugins offer. The list is read
 *  again whenever the menu is opened or a window opens, so a plugin written a moment ago
 *  is in it. */
export function PluginLauncher(): JSX.Element {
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
        align="left"
        trigger={
          <span
            aria-label="Plugin windows"
            title="Plugin windows"
            class="hover:bg-raised hover:text-bright"
            onPointerDown={refresh}
          >
            <StatusCell>
              <Icon name="grid" size={16} />
            </StatusCell>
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
          },
        }))}
      />
    </Show>
  );
}
