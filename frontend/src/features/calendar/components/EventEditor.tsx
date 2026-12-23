import { createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Checkbox,
  Input,
  Modal,
  Row,
  SavingFields,
  Select,
  Stack,
  Text,
  discardThen,
  errorText,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { browserZone } from "../data";
import { saveForm, type EditorSeed, type EditTarget } from "../editEvent";
import {
  formChanged,
  formProblem,
  moveStart,
  setAllDay,
  type EventForm,
} from "../eventForm";
import type { Calendar } from "../model";
import { recurrenceOptions } from "../recurrence";
import { occurrenceNote, seriesNote } from "../series";
import { saveNote } from "../serverNote";

const TITLES: Record<EditTarget["kind"], string> = {
  event: "Edit event",
  series: "Edit series",
  occurrence: "Edit occurrence",
};

/** What the save reaches, when that isn't one ordinary event. */
function scopeNote(target: EditTarget | undefined): string | null {
  if (target?.kind === "series") return seriesNote(target.event);
  return target?.kind === "occurrence" ? occurrenceNote(target.event) : null;
}

/** The form for a new or stored event (`CAL-1`). Mount it per seed: it keeps its own copy. */
export function EventEditor(props: {
  seed: EditorSeed;
  /** The calendars an event can go on. */
  calendars: Calendar[];
  /** Whether a question that names the event may stay on screen. Reactive. */
  during: () => boolean;
  onClose: () => void;
}): JSX.Element {
  const [form, setForm] = createSignal<EventForm>(() => props.seed.form);
  const saves = createFormSave();
  const target = () => props.seed.target;
  const title = () => {
    const kind = target()?.kind;
    return kind ? TITLES[kind] : "New event";
  };
  const scope = () => scopeNote(target());
  const options = () => recurrenceOptions(props.seed.form.recurrence);
  const set = (change: Partial<EventForm>) =>
    setForm((f) => ({ ...f, ...change }));

  const dirty = createMemo(() => formChanged(props.seed.form, form()));
  const problem = createMemo(() => formProblem(form()));
  const blocked = () =>
    problem() ?? (target() && !dirty() ? "Nothing has changed" : undefined);
  const calendar = (id: string | undefined) =>
    props.calendars.find((c) => c.id === id);
  const note = () =>
    saveNote(calendar(target()?.event.calendarId), calendar(form().calendarId));
  const datesWrong = () =>
    form().title.trim() !== "" && form().calendarId !== "" && !!problem();

  async function save(): Promise<void> {
    if (blocked()) return;
    const { seed, during } = props;
    const next = form();
    const sent = saves.start();
    if (!sent) return;
    try {
      if (!(await saveForm(seed, next, sent.here, during))) return;
      toast.success(
        `${seed.target ? "Saved" : "Created"} "${next.title.trim()}"`,
      );
      if (sent.here()) props.onClose();
    } catch (err) {
      toast.error(
        `Couldn't ${seed.target ? "save" : "create"} the event: ${errorText(err)}`,
      );
    } finally {
      sent.done();
    }
  }

  return (
    <Modal
      open
      dirty={dirty()}
      onClose={() => props.onClose()}
      onSubmit={save}
      title={title()}
      footer={
        <Row gap={2}>
          <Button
            variant="ghost"
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            leading={target() ? "check" : "plus"}
            pending={saves.saving()}
            disabled={!!blocked()}
            disabledReason={blocked()}
            onClick={save}
          >
            {target() ? "Save" : "Create"}
          </Button>
        </Row>
      }
    >
      <SavingFields saving={saves.saving()}>
        <Stack gap={4}>
          <Show when={scope()}>
            <Text variant="caption" tone="dim">
              {scope()}
            </Text>
          </Show>
          <Input
            label="Title"
            value={form().title}
            onInput={(e) => set({ title: e.currentTarget.value })}
            autofocus
          />
          <Checkbox
            label="All day"
            checked={form().allDay}
            onChange={(allDay) => setForm((f) => setAllDay(f, allDay))}
          />
          <Row gap={2} align="end">
            <Input
              label={form().allDay ? "First day" : "Start"}
              type="date"
              fieldClass="flex-1 min-w-0"
              value={form().startDay}
              onInput={(e) => {
                const startDay = e.currentTarget.value;
                setForm((f) => moveStart(f, { startDay }));
              }}
            />
            <Show when={!form().allDay}>
              <Input
                aria-label="Start time"
                type="time"
                fieldClass="w-32 shrink-0"
                value={form().startTime}
                onInput={(e) => {
                  const startTime = e.currentTarget.value;
                  setForm((f) => moveStart(f, { startTime }));
                }}
              />
            </Show>
          </Row>
          <Row gap={2} align="end">
            <Input
              label={form().allDay ? "Last day" : "End"}
              type="date"
              fieldClass="flex-1 min-w-0"
              value={form().endDay}
              invalid={datesWrong()}
              onInput={(e) => set({ endDay: e.currentTarget.value })}
            />
            <Show when={!form().allDay}>
              <Input
                aria-label="End time"
                type="time"
                fieldClass="w-32 shrink-0"
                value={form().endTime}
                invalid={datesWrong()}
                onInput={(e) => set({ endTime: e.currentTarget.value })}
              />
            </Show>
          </Row>
          <Show when={datesWrong()}>
            <Text variant="caption" tone="alert">
              {problem()}
            </Text>
          </Show>
          <Input
            label="Location"
            value={form().location}
            onInput={(e) => set({ location: e.currentTarget.value })}
            placeholder="Optional"
          />
          <Show when={target()?.kind !== "occurrence"}>
            <Select
              label="Repeats"
              value={form().recurrence}
              onChange={(value) => {
                const choice = options().find((o) => o.value === value);
                if (choice) set({ recurrence: choice.value });
              }}
              options={options()}
            />
            <Select
              label="Calendar"
              value={form().calendarId}
              onChange={(calendarId) => set({ calendarId })}
              options={props.calendars.map((c) => ({
                value: c.id,
                label: c.name,
              }))}
            />
          </Show>
          <Show when={note()}>
            <Text variant="caption" tone="dim">
              {note()}
            </Text>
          </Show>
          <Show when={!form().allDay}>
            <Text variant="caption" tone="dim">
              Times are in {browserZone()}.
            </Text>
          </Show>
        </Stack>
      </SavingFields>
    </Modal>
  );
}
