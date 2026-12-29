import type { EmailLabel } from "./model";

const NAME_MAX = 225;

const same = (a: string, b: string): boolean =>
  a.toLowerCase() === b.toLowerCase();

export function matchingLabels(
  labels: EmailLabel[],
  typed: string,
): EmailLabel[] {
  const wanted = typed.trim().toLowerCase();
  return labels.filter(({ name }) => name.toLowerCase().includes(wanted));
}

/** Why a label can't have this name, or "" when it can. Blank is only not ready yet.
 *
 * @param current The label being renamed, which may keep its name.
 */
export function nameProblem(
  typed: string,
  labels: EmailLabel[],
  current?: EmailLabel,
): string {
  const name = typed.trim();
  if (!name) return "";
  if (name.length > NAME_MAX) return `Use at most ${NAME_MAX} characters.`;
  if (name.startsWith("\\")) return "It can't start with a backslash.";
  if (name.split("/").some((part) => !part.trim()))
    return "Put a name on both sides of a slash.";
  if (current && name.startsWith(`${current.name}/`))
    return "A label can't be nested under itself.";
  if (labels.some((l) => l.id !== current?.id && same(l.name, name)))
    return "There is already a label with this name.";
  return "";
}

/** Whether to offer making a label out of what was typed to find one. */
export function canCreate(labels: EmailLabel[], typed: string): boolean {
  return typed.trim() !== "" && nameProblem(typed, labels) === "";
}
