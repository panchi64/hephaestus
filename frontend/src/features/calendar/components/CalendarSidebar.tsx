import { For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { ListRow, Panel, Resource, Row, Text, type TextTone } from "~/ui";
import { clockTime } from "~/lib/format";
import { refreshCalendarEvents, refreshCalendars } from "../data";
import { upcomingEvents } from "../days";
import type { Calendar, Occurrence, SyncFailure } from "../model";
import { dayOf } from "../series";
import { calendarSync } from "../syncState";
import { CalendarMark } from "./CalendarMark";

const UPCOMING = 5;

/** The calendars with their sync state, and the next few events. */
export function CalendarSidebar(props: {
  calendars: Accessor<Calendar[]>;
  /** Events from today on, whichever month is on screen. */
  upcoming: Accessor<Occurrence[]>;
  failedSyncs: SyncFailure[];
  now: number;
  onEvent: (event: Occurrence) => void;
}): JSX.Element {
  const syncTone = (tone: "bright" | "dim" | "alert"): TextTone =>
    tone === "alert" ? "alert" : "dim";
  return (
    <aside class="hidden w-56 shrink-0 flex-col gap-4 lg:flex">
      <Panel label="Calendars" flush>
        <Resource
          data={props.calendars}
          errorMessage="Couldn't load your calendars"
          onRetry={refreshCalendars}
          isEmpty={(rows) => rows.length === 0}
          emptyMessage="No calendars yet"
        >
          {(rows) => (
            <For each={rows()}>
              {(cal) => {
                const sync = () =>
                  calendarSync(cal, props.failedSyncs, new Date(props.now));
                return (
                  <>
                    <ListRow
                      label={
                        <Row gap={2} align="center">
                          <CalendarMark tone={cal.tone} />
                          <span class="min-w-0 truncate">{cal.name}</span>
                        </Row>
                      }
                      right={
                        <Text variant="micro" tone={syncTone(sync().tone)}>
                          {sync().label}
                        </Text>
                      }
                    />
                    <Show when={sync().reason}>
                      {(reason) => (
                        <Text
                          as="p"
                          variant="caption"
                          tone="dim"
                          class="px-3 pb-2 break-words"
                        >
                          {reason()}
                        </Text>
                      )}
                    </Show>
                  </>
                );
              }}
            </For>
          )}
        </Resource>
      </Panel>

      <Panel label="Upcoming" flush>
        <Resource
          data={props.upcoming}
          errorMessage="Couldn't load upcoming events"
          onRetry={refreshCalendarEvents}
          isEmpty={(rows) =>
            upcomingEvents(rows, props.now, UPCOMING).length === 0
          }
          emptyMessage="No upcoming events"
        >
          {(rows) => (
            <For each={upcomingEvents(rows(), props.now, UPCOMING)}>
              {(evt) => (
                <ListRow
                  label={evt.title}
                  content
                  description={
                    <Text variant="micro" tone="dim">
                      {evt.allDay ? "All day" : clockTime(evt.start)}
                    </Text>
                  }
                  onClick={() => props.onEvent(evt)}
                  right={
                    <Text variant="micro" tone="dim">
                      {dayOf(evt)}
                    </Text>
                  }
                />
              )}
            </For>
          )}
        </Resource>
      </Panel>
    </aside>
  );
}
