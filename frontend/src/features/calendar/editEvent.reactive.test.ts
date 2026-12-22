import { afterAll, beforeEach, expect, test } from "bun:test";
import { flush } from "solid-js";
import { current, settle } from "~/ui/components/confirmState";
import { chooseEdit, saveForm, type EditorSeed } from "./editEvent";
import { formFromEvent } from "./eventForm";
import type { LostDate, Occurrence, StoredEvent } from "./model";

const real = globalThis.fetch;

let sent: { request: string; body: unknown }[] = [];
/** The changed dates a series edit is refused over until it names them all. */
let losing: LostDate[] = [];

beforeEach(() => {
  sent = [];
  losing = [];
  Object.assign(globalThis, {
    fetch: (url: string, init?: RequestInit) => {
      const { pathname, search } = new URL(String(url));
      const body: unknown = init?.body ? JSON.parse(String(init.body)) : null;
      const method = init?.method ?? "GET";
      sent.push({
        request: `${method} ${pathname}${decodeURIComponent(search)}`,
        body,
      });
      const agreed = JSON.stringify(body);
      if (
        method === "PATCH" &&
        losing.some((each) => !agreed.includes(each.originalStart))
      )
        return Promise.resolve(
          Response.json(
            { detail: "it would lose dates", changedDates: losing },
            { status: 428 },
          ),
        );
      return Promise.resolve(
        Response.json({
          id: "e1",
          calendarId: "c1",
          title: "Standup",
          start: "2020-06-01T10:00:00Z",
          end: "2020-06-01T10:30:00Z",
          allDay: false,
          rrule: "FREQ=DAILY",
          changedDates: ["2020-06-09T10:00:00Z"],
        }),
      );
    },
  });
});

afterAll(() => {
  Object.assign(globalThis, { fetch: real });
});

const pause = async (): Promise<void> => {
  await new Promise((r) => setTimeout(r, 0));
  flush();
};

/** Moved from the 9th to the 10th. */
const date: Occurrence = {
  id: "e1@9",
  eventId: "e1",
  calendarId: "c1",
  title: "Review",
  start: "2020-06-10T10:00:00Z",
  end: "2020-06-10T10:30:00Z",
  allDay: false,
  recurrence: "daily",
  recurring: true,
  originalStart: "2020-06-09T10:00:00Z",
  changed: true,
};
const series: StoredEvent = {
  ...date,
  id: "e1",
  title: "Standup",
  changedDates: 1,
};

const yes = (): boolean => true;
const read = <T>(task: () => Promise<T>): Promise<T> => task();
const seriesSeed: EditorSeed = {
  form: formFromEvent(series),
  target: { kind: "series", event: series },
};
const weekly = { ...seriesSeed.form, recurrence: "weekly" as const };

test("one date opens as it is now, the series as it is stored", async () => {
  const one = chooseEdit(date, read, yes, yes);
  await pause();
  expect(current()).toMatchObject({
    title: 'Edit "Review"?',
    confirmLabel: "Edit occurrence",
    alternateLabel: "Edit series",
  });
  settle("confirm");
  expect(await one).toEqual({
    form: formFromEvent(date),
    target: { kind: "occurrence", event: date },
  });

  const all = chooseEdit(date, read, yes, yes);
  await pause();
  settle("alternate");
  expect(await all).toMatchObject({
    form: { title: "Standup" },
    target: { kind: "series", event: { changedDates: 1 } },
  });
});

test("nothing opens on Cancel, or asks once the event is closed", async () => {
  const cancelled = chooseEdit(date, read, yes, yes);
  await pause();
  settle("cancel");
  expect(await cancelled).toBeNull();

  expect(await chooseEdit(date, read, () => false, yes)).toBeNull();
  flush();
  expect(current()).toBeNull();
});

test("an event that doesn't repeat opens without a question", async () => {
  const single = { ...date, recurring: false, recurrence: "none" as const };
  const seed = await chooseEdit(single, read, yes, yes);
  expect(seed?.target?.kind).toBe("event");
  expect(sent).toEqual([]);
});

test("one date is saved by its original start, with only what changed", async () => {
  const form = formFromEvent(date);
  const seed: EditorSeed = {
    form,
    target: { kind: "occurrence", event: date },
  };
  expect(await saveForm(seed, { ...form, title: "Retro" }, yes, yes)).toBe(
    true,
  );
  expect(sent).toEqual([
    {
      request:
        "PATCH /calendar/events/e1/occurrences?originalStart=2020-06-09T10:00:00Z",
      body: { title: "Retro" },
    },
  ]);
});

/** The date moved from the 9th to the 10th, and one that kept its day. */
const moved: LostDate = {
  originalStart: "2020-06-09T10:00:00Z",
  start: "2020-06-10T10:00:00Z",
  allDay: false,
};
const kept: LostDate = {
  originalStart: "2020-06-16T10:00:00Z",
  start: "2020-06-16T12:00:00Z",
  allDay: false,
};

test("a series that would lose changed dates is saved only after a yes", async () => {
  losing = [moved];
  const declined = saveForm(seriesSeed, weekly, yes, yes);
  await pause();
  expect(current()).toMatchObject({
    title: 'Save "Standup" and delete changed dates?',
    confirmLabel: "Save and delete",
    cancelLabel: "Keep editing",
    tone: "alert",
  });
  expect(current()?.detail).toContain("no place for June 10 2020, which");
  settle("cancel");
  expect(await declined).toBe(false);
  expect(sent.map((s) => s.body)).toEqual([{ rrule: "FREQ=WEEKLY" }]);

  const agreed = saveForm(seriesSeed, weekly, yes, yes);
  await pause();
  settle("confirm");
  expect(await agreed).toBe(true);
  expect(sent.at(-1)?.body).toEqual({
    rrule: "FREQ=WEEKLY",
    dropChangedDates: [moved.originalStart],
  });
});

test("a date changed while the question was open is asked about before it goes", async () => {
  losing = [moved];
  const save = saveForm(seriesSeed, weekly, yes, yes);
  await pause();
  losing = [moved, kept];
  settle("confirm");
  await pause();
  expect(current()?.detail).toContain(
    "no place for June 10 2020 and June 16 2020, which",
  );
  settle("confirm");
  expect(await save).toBe(true);
  expect(sent.map((s) => s.body)).toEqual([
    { rrule: "FREQ=WEEKLY" },
    { rrule: "FREQ=WEEKLY", dropChangedDates: [moved.originalStart] },
    {
      rrule: "FREQ=WEEKLY",
      dropChangedDates: [moved.originalStart, kept.originalStart],
    },
  ]);
});

test("a form closed during the save asks nothing and says it wasn't saved", async () => {
  losing = [moved];
  const save = saveForm(seriesSeed, weekly, () => false, yes);
  await expect(save).rejects.toMatchObject({ status: 428 });
  flush();
  expect(current()).toBeNull();
});
