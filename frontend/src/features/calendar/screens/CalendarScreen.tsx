import { createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  ASSET_IDS,
  Button,
  EmptyState,
  InstrumentBand,
  PageHeader,
  Resource,
  Row,
  Stack,
  Text,
  choose,
  errorText,
  toast,
} from "~/ui";
import { monthHeading, plural } from "~/lib/format";
import { createInFlight } from "~/lib/inFlight";
import { createSettled } from "~/lib/settled";
import { useNow } from "~/lib/useNow";
import { CalendarSidebar } from "../components/CalendarSidebar";
import { EventDetail } from "../components/EventDetail";
import { EventEditor, type EditorSeed } from "../components/EventEditor";
import { MonthGrid } from "../components/MonthGrid";
import { QuickAdd } from "../components/QuickAdd";
import {
  createLocalCalendar,
  deleteEvent,
  deleteOccurrence,
  fetchStoredEvent,
  refreshCalendarEvents,
  syncCalendars,
  useCalendarEvents,
  useCalendars,
} from "../data";
import { addMonths, eventsInMonth, monthOf, monthWindow } from "../days";
import { deletionDetail } from "../deletion";
import { formFromEvent, newEventForm, writableCalendars } from "../eventForm";
import type { CalendarEvent, SyncFailure } from "../model";
import { failureText, overallSync } from "../syncState";

/** Stands in for a figure whose read hasn't landed or has failed. */
const UNKNOWN = "—";

export function CalendarScreen(): JSX.Element {
  const now = useNow(60_000);
  const thisMonth = createMemo(() => monthOf(new Date(now())).getTime());
  const [monthAt, setMonthAt] = createSignal(monthOf(new Date()).getTime());
  const month = createMemo(() => new Date(monthAt()));

  const calendars = useCalendars();
  const calendarsNow = createSettled(calendars);
  const events = useCalendarEvents(() => monthWindow(month()));
  const eventsNow = createSettled(events);
  // Its own window, so paging to another month doesn't empty the list.
  const upcoming = useCalendarEvents(() => monthWindow(new Date(thisMonth())));

  const [selected, setSelected] = createSignal<CalendarEvent | null>(null);
  const [editor, setEditor] = createSignal<EditorSeed | null>(null);
  const [failedSyncs, setFailedSyncs] = createSignal<SyncFailure[]>([]);
  const busy = createInFlight<"sync" | "open" | "delete" | "calendar">();

  const calendarOf = (evt: CalendarEvent) =>
    calendarsNow.value()?.find((c) => c.id === evt.calendarId);

  const heading = () => monthHeading(month(), new Date(now()));
  const writable = createMemo(() =>
    writableCalendars(calendarsNow.value() ?? []),
  );
  const noCalendars = () => calendarsNow.value()?.length === 0;
  const blocked = (): string | undefined => {
    if (writable().length > 0) return undefined;
    if (calendarsNow.failed()) return "Your calendars couldn't be loaded";
    if (!calendarsNow.value()) return "Your calendars are still loading";
    return noCalendars()
      ? "Add a calendar first"
      : "Every calendar here is read-only";
  };
  const linked = () => (calendarsNow.value() ?? []).some((c) => c.synced);

  const syncReading = () => {
    if (busy.has("sync")) return { label: "Syncing", tone: "info" as const };
    const rows = calendarsNow.failed() ? undefined : calendarsNow.value();
    return rows
      ? overallSync(rows, failedSyncs(), new Date(now()))
      : { label: UNKNOWN, tone: "dim" as const };
  };
  const eventCount = () => {
    const rows = eventsNow.failed() ? undefined : eventsNow.value();
    return rows ? String(eventsInMonth(rows, month()).length) : UNKNOWN;
  };
  const calendarCount = () => {
    const rows = calendarsNow.failed() ? undefined : calendarsNow.value();
    return rows ? String(rows.length) : UNKNOWN;
  };

  function openNew(day: Date): void {
    const calendar = writable()[0];
    if (!calendar) return;
    setEditor({ form: newEventForm(day, new Date(), calendar.id) });
  }

  async function openEdit(evt: CalendarEvent): Promise<void> {
    await busy.run("open", async () => {
      try {
        const stored = evt.recurring
          ? await fetchStoredEvent(evt.eventId)
          : evt;
        setEditor({ form: formFromEvent(stored), event: stored });
        setSelected(null);
      } catch (err) {
        toast.error(`Couldn't open the series: ${errorText(err)}`);
      }
    });
  }

  async function remove(evt: CalendarEvent): Promise<void> {
    const calendar = calendarOf(evt);
    await busy.run("delete", async () => {
      try {
        const series = evt.recurring
          ? await fetchStoredEvent(evt.eventId)
          : undefined;
        const choice = await choose({
          title: `Delete "${evt.title}"?`,
          detail: deletionDetail(evt, series, calendar),
          tone: "alert",
          confirmLabel: series ? "Delete series" : "Delete",
          alternateLabel: series ? "Delete occurrence" : "",
        });
        if (choice === "cancel") return;
        const one = choice === "alternate";
        if (one) await deleteOccurrence(evt);
        else await deleteEvent(evt.eventId);
        setSelected(null);
        const what = series ? "Series" : "Event";
        toast.success(`${one ? "Occurrence" : what} deleted`);
      } catch (err) {
        toast.error(`Couldn't delete the event: ${errorText(err)}`);
      }
    });
  }

  async function sync(): Promise<void> {
    await busy.run("sync", async () => {
      try {
        const { changed, failed } = await syncCalendars();
        setFailedSyncs(failed);
        if (failed.length > 0) toast.error(failureText(failed));
        else
          toast.success(
            changed > 0 ? `Synced ${plural(changed, "change")}` : "Up to date",
          );
      } catch (err) {
        toast.error(`Couldn't sync: ${errorText(err)}`);
      }
    });
  }

  async function addCalendar(): Promise<void> {
    await busy.run("calendar", async () => {
      try {
        await createLocalCalendar("Personal");
      } catch (err) {
        toast.error(`Couldn't add a calendar: ${errorText(err)}`);
      }
    });
  }

  const newEventButton = (): JSX.Element => (
    <Button
      variant="primary"
      leading="plus"
      disabled={!!blocked()}
      disabledReason={blocked()}
      onClick={() => openNew(new Date())}
    >
      New event
    </Button>
  );

  return (
    <Stack gap={6}>
      <PageHeader
        title="Calendar"
        subtitle="Your events, and sync with CalDAV calendars."
        assetId={ASSET_IDS.calendar}
        actions={
          <Row gap={2}>
            <Button
              variant="ghost"
              leading="refresh"
              pending={busy.has("sync")}
              pendingLabel="Syncing"
              disabled={!linked()}
              disabledReason="No calendar here is linked to a server"
              onClick={sync}
            >
              Sync
            </Button>
            {newEventButton()}
          </Row>
        }
      />

      <InstrumentBand
        items={[
          { label: "Month", value: heading() },
          { label: "Events this month", value: eventCount() },
          { label: "Calendars", value: calendarCount() },
          {
            label: "Sync",
            value: syncReading().label,
            tone: syncReading().tone,
          },
        ]}
      />

      <div class="flex min-h-0 gap-4">
        <CalendarSidebar
          calendars={calendars}
          upcoming={upcoming}
          failedSyncs={failedSyncs()}
          now={now()}
          onEvent={setSelected}
        />

        <div class="flex min-w-0 flex-1 flex-col gap-3">
          <Row gap={2} align="center">
            <Button
              variant="ghost"
              leading="chevron-left"
              size="sm"
              aria-label="Previous month"
              onClick={() => setMonthAt(addMonths(month(), -1).getTime())}
            />
            <Text variant="readout" tone="bright">
              {heading()}
            </Text>
            <Button
              variant="ghost"
              leading="chevron-right"
              size="sm"
              aria-label="Next month"
              onClick={() => setMonthAt(addMonths(month(), 1).getTime())}
            />
            <Button size="sm" onClick={() => setMonthAt(thisMonth())}>
              Today
            </Button>
          </Row>

          <QuickAdd calendarId={writable()[0]?.id} blocked={blocked()} />

          <Resource
            data={events}
            loadingLabel="Loading events"
            errorMessage="Couldn't load your events"
            onRetry={refreshCalendarEvents}
          >
            {(rows) => (
              <>
                <MonthGrid
                  month={month()}
                  now={now()}
                  events={rows()}
                  calendars={calendarsNow.value() ?? []}
                  onEvent={setSelected}
                  onDay={blocked() ? undefined : openNew}
                />
                <Show
                  when={noCalendars()}
                  fallback={
                    <Show when={eventsInMonth(rows(), month()).length === 0}>
                      <EmptyState
                        message="No events this month"
                        action={newEventButton()}
                      />
                    </Show>
                  }
                >
                  <EmptyState
                    message="No calendars yet"
                    hint="Events need a calendar to go on."
                    action={
                      <Button
                        variant="primary"
                        leading="plus"
                        pending={busy.has("calendar")}
                        onClick={addCalendar}
                      >
                        Add calendar
                      </Button>
                    }
                  />
                </Show>
              </>
            )}
          </Resource>
        </div>
      </div>

      <Show when={selected()}>
        {(evt) => (
          <EventDetail
            event={evt()}
            calendar={calendarOf(evt())}
            opening={busy.has("open")}
            deleting={busy.has("delete")}
            onClose={() => setSelected(null)}
            onEdit={() => void openEdit(evt())}
            onDelete={() => void remove(evt())}
          />
        )}
      </Show>

      <Show when={editor()} keyed>
        {(seed) => (
          <EventEditor
            seed={seed}
            calendars={writable()}
            onClose={() => setEditor(null)}
          />
        )}
      </Show>
    </Stack>
  );
}
