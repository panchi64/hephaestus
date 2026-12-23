import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useLocation } from "@solidjs/router";
import { pluginEnabled } from "~/lib/stores/builtinPlugins";
import { pluginOfHref } from "~/plugins/registry";
import {
  ASSET_IDS,
  Icon,
  ListRow,
  RailIconButton,
  StatusBar,
  StatusCell,
  Tooltip,
} from "~/ui";
import { useSettingsRoute } from "~/app/settings-dialog";
import { RecentsRail } from "~/features/chat/components/RecentsRail";
import {
  AREAS,
  areaForPath,
  railRows,
  type NavArea,
  type NavItem,
} from "../nav";
import { NotificationBell } from "../notifications/NotificationBell";
import { PluginLauncher } from "../plugin-windows";
import { splashHeld } from "../Splash";
import { AreaSection } from "./AreaSection";
import { LockCell } from "./LockCell";
import { navMeta } from "./navMeta";
import { OfflineCell } from "./OfflineCell";
import { ProjectSwitcher } from "./ProjectSwitcher";
import { RailFrame } from "./RailFrame";
import {
  closeRailOverPage,
  railCollapsed,
  setRailCollapsed,
  toggleRailCollapsed,
} from "./railShape";

/** A destination kept outside the one area. */
function PinRow(props: { item: NavItem; active: boolean }): JSX.Element {
  return (
    <Tooltip
      delay={1000}
      side="right"
      label={props.item.description}
      class="block w-full"
    >
      <ListRow
        variant="nav"
        label={props.item.label}
        leading={props.item.icon}
        href={props.item.href}
        selected={props.active}
        right={navMeta(props.item)}
      />
    </Tooltip>
  );
}

/** The rail: the thread list as its body, with the few true destinations in the
 *  footer. Configuration lives in the settings dialog, not here.
 *
 *  COMMS sits in the footer because mail and a calendar are things you check, not the
 *  thing you are doing. It is collapsed unless the route is inside it.
 *
 *  Collapsed, the same rail is a 48px strip: the threads worth a glance as their state
 *  squares, and every destination as an icon. */
export function Sidebar(): JSX.Element {
  const location = useLocation();
  const settings = useSettingsRoute();
  const activeArea = () => areaForPath(location.pathname);
  const isActive = (href: string) =>
    location.pathname === href || location.pathname.startsWith(`${href}/`);

  // A switched-off built-in plugin's pages drop out of the rail; the routes stay
  // registered and say the plugin is off.
  const comms = (): NavArea => ({
    ...AREAS[0],
    items: AREAS[0].items.filter((item) => {
      const plugin = pluginOfHref(item.href);
      return plugin === undefined || pluginEnabled(plugin);
    }),
  });
  // Open when the route is inside COMMS, otherwise whatever the operator last toggled.
  const [commsOverride, setCommsOverride] = createSignal<boolean>();
  const commsOpen = (): boolean =>
    commsOverride() ?? activeArea()?.id === comms().id;

  const destinations = (): NavItem[] => [
    ...railRows("footer"),
    ...comms().items,
  ];

  return (
    <RailFrame
      brandHref="/"
      assetId={ASSET_IDS.workspaceRail}
      collapsed={railCollapsed()}
      brandEnd={
        <RailIconButton
          icon="panel-right"
          flip
          label={railCollapsed() ? "Expand the rail" : "Collapse the rail"}
          aria-expanded={railCollapsed() ? "false" : "true"}
          onClick={toggleRailCollapsed}
        />
      }
      footer={
        <Show
          when={railCollapsed()}
          fallback={
            <>
              {/* The corpus and the compare bench sit here for the same reason as COMMS:
                  above the threads they would compete with chat for the top of the rail. */}
              <For each={railRows("footer")}>
                {(item) => <PinRow item={item} active={isActive(item.href)} />}
              </For>

              <AreaSection
                area={comms()}
                active={activeArea()?.id === comms().id}
                open={commsOpen}
                onToggle={() => setCommsOverride(!commsOpen())}
              />

              {/* A line of its own: beside them it would cut the strip's words short. */}
              <OfflineCell variant="row" />
              {/* Settings opens a dialog and changes no route, so it is a button, not a
                  destination row. */}
              <StatusBar
                variant="recede"
                start={
                  <Tooltip
                    delay={1000}
                    side="right"
                    label="Preferences, connections, and the state of the machine"
                    class="flex flex-1"
                  >
                    <StatusCell
                      active={settings.open()}
                      onClick={() => settings.show()}
                      class="flex-1 px-3"
                    >
                      <Icon name="settings" size={16} />
                      settings
                    </StatusCell>
                  </Tooltip>
                }
                end={
                  <>
                    <PluginLauncher variant="cell" />
                    <NotificationBell variant="cell" />
                    <LockCell />
                  </>
                }
              />
            </>
          }
        >
          <div class="flex flex-col items-center gap-0.5 p-2">
            <For each={destinations()}>
              {(item) => (
                <RailIconButton
                  icon={item.icon}
                  label={item.label}
                  href={item.href}
                  active={isActive(item.href)}
                />
              )}
            </For>
            <OfflineCell variant="square" />
            <PluginLauncher variant="square" />
            <NotificationBell variant="square" />
            <RailIconButton
              icon="settings"
              label="Settings"
              active={settings.open()}
              onClick={() => settings.show()}
            />
            <LockCell variant="square" />
          </div>
        </Show>
      }
    >
      {/* Mounted on every route, not only `/chat`, so the conversation list stays put
          while you look at anything else. One instance in both shapes: its list
          subscription, key bindings and private-lock handling must not stop when the rail
          collapses. */}
      <RecentsRail
        filter={<ProjectSwitcher />}
        collapsed={railCollapsed()}
        covered={splashHeld()}
        onExpand={() => setRailCollapsed(false)}
        onChosen={closeRailOverPage}
      />
    </RailFrame>
  );
}
