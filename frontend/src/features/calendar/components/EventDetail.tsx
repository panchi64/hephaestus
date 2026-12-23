import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Field, Modal, Row, Stack } from "~/ui";
import { dateTime, shortDate } from "~/lib/format";
import { eventDays } from "../days";
import type { Calendar, CalendarEvent, Occurrence } from "../model";
import { changedAlone, repeatsLabel } from "../series";
import { CalendarMark } from "./CalendarMark";

const READ_ONLY = "This calendar is read-only";

function When(props: { event: CalendarEvent }): JSX.Element {
  const days = () => (props.event.allDay ? eventDays(props.event) : null);
  return (
    <Show
      when={days()}
      fallback={
        <Row gap={4}>
          <Field label="Start" value={dateTime(props.event.start)} />
          <Field label="End" value={dateTime(props.event.end)} />
        </Row>
      }
    >
      {(span) => (
        <Field
          label="All day"
          value={
            span().first.getTime() === span().last.getTime()
              ? shortDate(span().first)
              : `${shortDate(span().first)} to ${shortDate(span().last)}`
          }
        />
      )}
    </Show>
  );
}

export function EventDetail(props: {
  event: Occurrence;
  calendar: Calendar | undefined;
  /** The editor is loading what it needs. */
  opening: boolean;
  deleting: boolean;
  onClose: () => void;
  onEdit: () => void;
  onDelete: () => void;
}): JSX.Element {
  const readOnly = () => props.calendar?.readOnly === true;
  return (
    <Modal
      open
      dirty={false}
      onClose={() => props.onClose()}
      title="Event"
      footer={
        <Row gap={2}>
          <Button variant="ghost" onClick={() => props.onClose()}>
            Close
          </Button>
          <Button
            variant="danger"
            leading="trash"
            pending={props.deleting}
            disabled={readOnly()}
            disabledReason={READ_ONLY}
            onClick={() => props.onDelete()}
          >
            Delete
          </Button>
          <Button
            variant="primary"
            leading="edit"
            pending={props.opening}
            disabled={readOnly()}
            disabledReason={READ_ONLY}
            onClick={() => props.onEdit()}
          >
            Edit
          </Button>
        </Row>
      }
    >
      <Stack gap={4}>
        <Field label="Title" value={props.event.title} />
        <When event={props.event} />
        <Show when={props.event.location}>
          <Field label="Location" value={props.event.location} />
        </Show>
        <Field label="Repeats" value={repeatsLabel(props.event)} />
        <Show when={changedAlone(props.event)}>
          <Field label="This date" value="Changed on its own" />
        </Show>
        <Show when={props.event.description}>
          <Field label="Description" value={props.event.description} />
        </Show>
        <Show when={props.calendar}>
          {(cal) => (
            <Field
              label="Calendar"
              value={
                <Row gap={2} align="center">
                  <CalendarMark tone={cal().tone} />
                  <span>{cal().name}</span>
                </Row>
              }
            />
          )}
        </Show>
      </Stack>
    </Modal>
  );
}
