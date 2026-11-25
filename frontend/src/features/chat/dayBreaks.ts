import { localDayKey } from "~/lib/format";

/** The ids of the turns that open a new local day, for the transcript's day dividers.
 *
 *  The first turn opens one only when it is not from today: a thread held in one
 *  sitting needs no heading saying so. A stamp that does not parse neither opens a
 *  day nor ends one. */
export function dayBreaks(
  messages: readonly { id: string; createdAt: string }[],
  now: number,
): Set<string> {
  const today = localDayKey(new Date(now).toISOString());
  const breaks = new Set<string>();
  let previous: string | null = null;
  for (const message of messages) {
    const day = localDayKey(message.createdAt);
    if (day === null) continue;
    if (previous === null ? day !== today : day !== previous)
      breaks.add(message.id);
    previous = day;
  }
  return breaks;
}
