import { createMemo, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { openThread, useChatSessions } from "~/features/chat/data";
import { degraded } from "~/features/dashboard/activity";
import { refreshOverview, useOverview } from "~/features/dashboard/data";
import type { CapabilityHealth } from "~/features/dashboard/model";
import { serviceCount } from "~/features/health/components/status";
import { openableSection } from "~/features/health/remediation";
import { clockTime, weekdayDate } from "~/lib/format";
import { createSettled } from "~/lib/settled";
import {
  awaitingInput,
  chatBusy,
  chatThreadId,
} from "~/lib/stores/chatActivity";
import { backendReachable } from "~/lib/stores/connectivity";
import { useNow } from "~/lib/useNow";
import {
  cx,
  Icon,
  StatusBar,
  StatusCell,
  StatusDot,
  Text,
  Tooltip,
  type Status,
} from "~/ui";
import { stationActivity } from "./ambient/activity";
import { NotificationBell } from "./notifications/NotificationBell";
import { PluginLauncher } from "./plugin-windows";
import { useSettingsRoute } from "./settings-dialog";
import { LockCell, railCollapsed, railNarrow, railWidth } from "./sidebar";

/** Faults named in full before the rest become a count. */
const NAMED_FAULTS = 2;
/** A rail this wide or less leaves the lock key its glyph alone. */
const LOCK_WORD_WIDTH = 230;
/** The clock changes within this of the minute turning. */
const CLOCK_MS = 5_000;

const OFFLINE_DETAIL =
  "The backend is not answering. Requests are retried when you act; this clears on the first reply.";

function Reading(props: {
  status: Status;
  children: string;
  class?: string;
}): JSX.Element {
  return (
    <span class={cx("flex items-center gap-1.5", props.class)}>
      <StatusDot status={props.status} />
      <Text
        variant="meta"
        tone={
          props.status === "warn" || props.status === "alert"
            ? props.status
            : "default"
        }
      >
        {props.children}
      </Text>
    </span>
  );
}

/** The strip across the foot of the window: the keys that work on every page, then
 *  whether anything is running, waiting or broken, and the time. Grayscale at rest. */
export function StationBar(): JSX.Element {
  return (
    <StatusBar
      nowrap
      class="heph-station"
      start={
        <>
          <Keys />
          <Show when={backendReachable()} fallback={<Offline />}>
            <Activity />
            <Health />
          </Show>
        </>
      }
      end={<Clock />}
    />
  );
}

function Keys(): JSX.Element {
  const settings = useSettingsRoute();
  const wide = () => !railCollapsed() && !railNarrow();
  return (
    <div
      class="flex shrink-0 items-stretch"
      // As wide as the rail, whose resize hairline is 3px past its edge. Keys that need more
      // room take it, since one cut short can hide the unread count.
      style={wide() ? { "min-width": `${railWidth() + 4}px` } : undefined}
    >
      <Tooltip
        delay={1000}
        side="top"
        label="Preferences, connections, and the state of the machine"
        class="flex"
      >
        <StatusCell
          aria-label="Settings"
          active={settings.open()}
          onClick={() => settings.show()}
          class="px-3"
        >
          <Icon name="settings" size={16} />
          <Show when={wide()}>settings</Show>
        </StatusCell>
      </Tooltip>
      <PluginLauncher />
      <NotificationBell />
      <div class="ml-auto flex">
        <LockCell label={wide() && railWidth() > LOCK_WORD_WIDTH} />
      </div>
    </div>
  );
}

function Offline(): JSX.Element {
  return (
    <span role="status" class="flex">
      <Tooltip label={OFFLINE_DETAIL} side="top" class="flex">
        <StatusCell>
          <Reading status="alert">Offline</Reading>
        </StatusCell>
      </Tooltip>
    </span>
  );
}

function Activity(): JSX.Element {
  const sessions = useChatSessions();
  const now = createMemo(() =>
    stationActivity(sessions() ?? [], {
      id: chatThreadId(),
      busy: chatBusy(),
      awaiting: awaitingInput(),
    }),
  );
  return (
    <>
      <Show when={sessions() && !now().running && !now().waiting.length}>
        <StatusCell>
          <Text variant="meta" tone="dim">
            Idle
          </Text>
        </StatusCell>
      </Show>
      <Show when={now().running}>
        <StatusCell>
          <Reading status="info">{`${now().running} running`}</Reading>
        </StatusCell>
      </Show>
      <Show when={now().waiting.length}>
        <StatusCell
          aria-label={`${now().waiting.length} waiting on you. Open the longest wait.`}
          onClick={() => openThread(now().waiting[0]!)}
        >
          <Reading status="warn">{`${now().waiting.length} waiting`}</Reading>
        </StatusCell>
      </Show>
    </>
  );
}

function Health(): JSX.Element {
  const settings = useSettingsRoute();
  const overview = createSettled(useOverview({ poll: false }));
  const caps = () =>
    overview.failed() ? undefined : overview.value()?.capabilities;
  const faults = createMemo(() => degraded(caps() ?? []));
  const worst = () => (faults()[0]?.status === "alert" ? "alert" : "warn");
  const fix = (cap: CapabilityHealth) =>
    settings.show(openableSection(cap.remediationSection ?? "health"));
  return (
    <>
      <Show when={overview.failed()}>
        <Tooltip
          label="The machine's health couldn't be read. Choose to try again."
          side="top"
          class="flex max-sm:hidden"
        >
          <StatusCell onClick={refreshOverview}>
            <Reading status="warn">Health unread</Reading>
          </StatusCell>
        </Tooltip>
      </Show>
      <Show when={caps()}>
        {(all) => (
          <>
            <StatusCell
              class="max-sm:hidden"
              onClick={() => settings.show("health")}
            >
              <Text variant="meta" tone="dim">
                {`${serviceCount(all()).nominal} of ${serviceCount(all()).active} nominal`}
              </Text>
            </StatusCell>
            <For each={faults().slice(0, NAMED_FAULTS)}>
              {(cap) => (
                <Tooltip
                  label={cap.detail}
                  side="top"
                  class="flex max-lg:hidden"
                >
                  <StatusCell onClick={() => fix(cap)}>
                    <Reading status={cap.status === "alert" ? "alert" : "warn"}>
                      {cap.label}
                    </Reading>
                  </StatusCell>
                </Tooltip>
              )}
            </For>
            <Show when={faults().length > NAMED_FAULTS}>
              <StatusCell
                class="max-lg:hidden"
                aria-label={`${faults().length - NAMED_FAULTS} more faults`}
                onClick={() => settings.show("health")}
              >
                {`+${faults().length - NAMED_FAULTS}`}
              </StatusCell>
            </Show>
            <Show when={faults().length}>
              <StatusCell
                class="max-sm:hidden lg:hidden"
                onClick={() => settings.show("health")}
              >
                <Reading status={worst()}>
                  {`${faults().length} ${faults().length === 1 ? "fault" : "faults"}`}
                </Reading>
              </StatusCell>
            </Show>
          </>
        )}
      </Show>
    </>
  );
}

function Clock(): JSX.Element {
  const now = useNow(CLOCK_MS);
  const day = createMemo(() => weekdayDate(new Date(now())));
  const time = createMemo(() => clockTime(new Date(now())));
  return (
    <StatusCell class="px-3">
      <Text variant="meta" tone="dim" class="max-lg:hidden">
        {day()} ·
      </Text>
      <Text variant="meta" tone="default" class="tabular-nums">
        {time()}
      </Text>
    </StatusCell>
  );
}
