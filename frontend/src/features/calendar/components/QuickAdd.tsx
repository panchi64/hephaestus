import { createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Input, Row, errorText, toast } from "~/ui";
import { shortDate } from "~/lib/format";
import { createInFlight } from "~/lib/inFlight";
import { createEvent, parseEventPhrase } from "../data";
import { eventDays } from "../days";

/** Adds an event from a typed phrase. */
export function QuickAdd(props: {
  calendarId: string | undefined;
  /** Why no event can be added, when none can. */
  blocked?: string;
}): JSX.Element {
  const [phrase, setPhrase] = createSignal("");
  const adding = createInFlight();
  const blocked = () =>
    props.blocked ?? (phrase().trim() ? undefined : "Type an event first");

  async function add(): Promise<void> {
    const text = phrase().trim();
    const calendarId = props.calendarId;
    if (!text || !calendarId || adding.any()) return;
    await adding.run(text, async () => {
      try {
        const draft = await parseEventPhrase(text);
        await createEvent({ ...draft, calendarId });
        setPhrase("");
        const days = eventDays(draft);
        toast.success(
          `Added "${draft.title}"${days ? ` on ${shortDate(days.first)}` : ""}`,
        );
      } catch (err) {
        toast.error(`Couldn't add the event: ${errorText(err)}`);
      }
    });
  }

  return (
    <Row gap={2} align="center">
      <Input
        value={phrase()}
        onInput={(e) => setPhrase(e.currentTarget.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.isComposing) void add();
        }}
        aria-label="Quick add"
        placeholder="Quick add, e.g. Team sync Monday 2 PM"
        fieldClass="flex-1 min-w-0"
        disabled={adding.any()}
      />
      <Button
        leading="plus"
        pending={adding.any()}
        pendingLabel="Adding"
        disabled={!!blocked()}
        disabledReason={blocked()}
        onClick={add}
      >
        Add
      </Button>
    </Row>
  );
}
