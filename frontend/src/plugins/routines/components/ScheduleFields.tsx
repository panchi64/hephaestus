import { For, onCleanup, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Input, Row, Select, Stack, Text } from "~/ui";
import { dateTime } from "~/lib/format";
import { cronWords } from "../cronWords";
import { parseSchedule, taskErrorMessage } from "../data";
import type { FormState } from "../formState";
import type { ScheduleType } from "../model";
import {
  isoToLocalInput,
  secondsToValueUnit,
  type IntervalUnit,
} from "../schedule";

function FieldError(props: { message: string }): JSX.Element {
  return (
    <Show when={props.message}>
      <Text variant="caption" tone="alert">
        {props.message}
      </Text>
    </Show>
  );
}

/** The schedule part of the routine form: a described phrase the backend reads, or the
 *  fields for each schedule type. */
export function ScheduleFields(props: {
  form: FormState;
  patch: (changes: Partial<FormState>) => void;
}): JSX.Element {
  // Fire times read from an earlier schedule no longer hold once it is edited.
  const edit = (changes: Partial<FormState>): void =>
    props.patch({ ...changes, scheduleError: "", upcoming: [] });

  // Closing the form disposes these fields; a reading that lands later belongs to no form.
  let closed = false;
  onCleanup(() => {
    closed = true;
  });

  async function readPhrase() {
    const phrase = props.form.phrase.trim();
    if (!phrase || props.form.parsing) return;
    props.patch({ parsing: true, parseError: "" });
    try {
      const { schedule, upcoming } = await parseSchedule(
        phrase,
        props.form.timezone,
      );
      if (closed) return;
      const interval = schedule.everySeconds
        ? secondsToValueUnit(schedule.everySeconds)
        : null;
      props.patch({
        scheduleType: schedule.type,
        runAtLocal: schedule.runAt ? isoToLocalInput(schedule.runAt) : "",
        intervalValue: interval?.value ?? props.form.intervalValue,
        intervalUnit: interval?.unit ?? props.form.intervalUnit,
        cron: schedule.cron ?? "",
        timezone: schedule.timezone || props.form.timezone,
        scheduleError: "",
        upcoming,
      });
    } catch (err) {
      if (closed) return;
      props.patch({
        parseError: taskErrorMessage(err, "Couldn't read that schedule"),
      });
    } finally {
      if (!closed) props.patch({ parsing: false });
    }
  }

  return (
    <>
      <Stack gap={1}>
        <Row gap={2} align="end">
          <Input
            label="Describe the schedule"
            fieldClass="flex-1 min-w-0"
            value={props.form.phrase}
            onInput={(e) => {
              props.patch({ phrase: e.currentTarget.value, parseError: "" });
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                void readPhrase();
              }
            }}
            placeholder="every weekday at 8am"
          />
          <Button
            variant="default"
            disabled={!props.form.phrase.trim()}
            pending={props.form.parsing}
            pendingLabel="Reading"
            onClick={() => void readPhrase()}
          >
            Read
          </Button>
        </Row>
        <FieldError message={props.form.parseError} />
      </Stack>

      <Select
        label="Schedule type"
        value={props.form.scheduleType}
        onChange={(v) => edit({ scheduleType: v as ScheduleType })}
        options={[
          { value: "cron", label: "Cron expression" },
          { value: "interval", label: "Recurring interval" },
          { value: "once", label: "One-time" },
          { value: "webhook", label: "Webhook" },
        ]}
      />

      <Show when={props.form.scheduleType === "once"}>
        <Stack gap={1}>
          <Input
            type="datetime-local"
            label="Run at *"
            value={props.form.runAtLocal}
            onInput={(e) => edit({ runAtLocal: e.currentTarget.value })}
          />
          <FieldError message={props.form.scheduleError} />
        </Stack>
      </Show>

      <Show when={props.form.scheduleType === "interval"}>
        <Row gap={2} align="end">
          <Input
            type="number"
            min="1"
            label="Every *"
            fieldClass="w-24"
            value={props.form.intervalValue}
            onInput={(e) => edit({ intervalValue: e.currentTarget.value })}
          />
          <Select
            aria-label="Interval unit"
            value={props.form.intervalUnit}
            onChange={(v) => edit({ intervalUnit: v as IntervalUnit })}
            options={[
              { value: "seconds", label: "Seconds" },
              { value: "minutes", label: "Minutes" },
              { value: "hours", label: "Hours" },
              { value: "days", label: "Days" },
            ]}
          />
        </Row>
        <FieldError message={props.form.scheduleError} />
      </Show>

      <Show when={props.form.scheduleType === "cron"}>
        <Stack gap={1}>
          <Input
            label="Cron *"
            value={props.form.cron}
            onInput={(e) => edit({ cron: e.currentTarget.value })}
            placeholder="0 8 * * *"
            hint={
              cronWords(props.form.cron) ??
              "Five fields: minute, hour, day of month, month, day of week."
            }
          />
          <FieldError message={props.form.scheduleError} />
        </Stack>
        <Input
          label="Time zone"
          value={props.form.timezone}
          onInput={(e) => edit({ timezone: e.currentTarget.value })}
          placeholder="Europe/Paris"
          hint="The IANA zone the cron fields are read in."
        />
      </Show>

      <Show when={props.form.upcoming.length > 0}>
        <Stack gap={1}>
          <Text variant="label" tone="dim">
            Upcoming
          </Text>
          <For each={props.form.upcoming}>
            {(at) => (
              <Text variant="micro" tone="dim" class="font-mono">
                {dateTime(at)}
              </Text>
            )}
          </For>
        </Stack>
      </Show>

      <Show when={props.form.scheduleType === "webhook"}>
        <Text variant="caption" tone="dim">
          Runs only when its webhook URL is called. The URL is made when you
          save the routine.
        </Text>
      </Show>
    </>
  );
}
