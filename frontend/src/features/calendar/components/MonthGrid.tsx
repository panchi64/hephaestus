import { createMemo, createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx, Panel, Text } from "~/ui";
import { localDay, shortDate } from "~/lib/format";
import { eventsByDay, monthGrid, startTimeOn } from "../days";
import type { Calendar, Occurrence } from "../model";
import { changedAlone } from "../series";
import { CalendarMark } from "./CalendarMark";

const DAYS_OF_WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const EVENTS_PER_DAY = 3;

function EventLine(props: {
  event: Occurrence;
  day: Date;
  tone?: Calendar["tone"];
  onOpen: () => void;
}): JSX.Element {
  const time = () => startTimeOn(props.event, props.day);
  const name = () => {
    const what = [time(), props.event.title].filter((part) => part).join(" ");
    return changedAlone(props.event) ? `${what}, changed on its own` : what;
  };
  return (
    <button
      type="button"
      title={name()}
      class="relative flex w-full items-baseline gap-1.5 py-0.5 text-left transition-colors hover:bg-raised md:px-1"
      onClick={() => props.onOpen()}
    >
      <Show when={props.tone}>
        {(tone) => <CalendarMark tone={tone()} class="max-md:hidden" />}
      </Show>
      <span class="flex min-w-0 flex-col">
        <Text variant="name" tone="bright" class="truncate">
          {props.event.title}
        </Text>
        <Show when={time()}>
          <Text variant="caption" tone="dim" class="max-md:hidden">
            {time()}
          </Text>
        </Show>
      </span>
    </button>
  );
}

/** The month as weeks from Monday. A day opens a new event on it. */
export function MonthGrid(props: {
  month: Date;
  now: number;
  events: Occurrence[];
  calendars: Calendar[];
  onEvent: (event: Occurrence) => void;
  /** Absent when there is no calendar to add an event to. */
  onDay?: (day: Date) => void;
}): JSX.Element {
  const days = createMemo(() => monthGrid(props.month));
  const placed = createMemo(() => eventsByDay(props.events, days()));
  const today = createMemo(() => localDay(new Date(props.now))?.getTime());
  const toneOf = (evt: Occurrence) =>
    props.calendars.find((c) => c.id === evt.calendarId)?.tone;
  const [expanded, setExpanded] = createSignal<number | null>(null);

  return (
    <Panel flush>
      <div class="grid grid-cols-7 border-b border-line">
        <For each={DAYS_OF_WEEK}>
          {(day) => (
            <div class="border-r border-line px-2 py-1 last:border-r-0">
              <Text variant="label" tone="dim">
                {day}
              </Text>
            </div>
          )}
        </For>
      </div>
      <div class="grid grid-cols-7">
        <For each={days()}>
          {(day) => {
            const key = day.getTime();
            const isToday = () => key === today();
            const inMonth = () => day.getMonth() === props.month.getMonth();
            const events = () => placed().get(key) ?? [];
            const open = () => expanded() === key;
            const shown = () =>
              open() ? events() : events().slice(0, EVENTS_PER_DAY);
            return (
              <div
                class={cx(
                  "relative min-h-20 min-w-0 border-b border-r border-line p-1 transition-colors nth-[7n]:border-r-0 hover:bg-raised",
                  isToday() && "bg-raised",
                )}
              >
                {/* Under the events, so the rest of the cell is the day's button. */}
                <Show when={props.onDay}>
                  {(onDay) => (
                    <button
                      type="button"
                      aria-label={`New event on ${shortDate(day)}`}
                      class="absolute inset-0"
                      onClick={() => onDay()(day)}
                    />
                  )}
                </Show>
                <Text
                  variant="label"
                  tone={isToday() ? "bright" : inMonth() ? "default" : "dim"}
                  class="pointer-events-none relative mb-1 block"
                >
                  {isToday() ? `[${day.getDate()}]` : String(day.getDate())}
                </Text>
                <For each={shown()}>
                  {(evt) => (
                    <EventLine
                      event={evt}
                      day={day}
                      tone={toneOf(evt)}
                      onOpen={() => props.onEvent(evt)}
                    />
                  )}
                </For>
                <Show when={events().length > EVENTS_PER_DAY}>
                  <button
                    type="button"
                    aria-expanded={open() ? "true" : "false"}
                    class="relative py-0.5 text-left whitespace-nowrap hover:bg-raised md:px-1"
                    onClick={() => setExpanded(open() ? null : key)}
                  >
                    <Text variant="micro" tone="dim">
                      {open()
                        ? "Show less"
                        : `${events().length - EVENTS_PER_DAY} more`}
                    </Text>
                  </button>
                </Show>
              </div>
            );
          }}
        </For>
      </div>
    </Panel>
  );
}
