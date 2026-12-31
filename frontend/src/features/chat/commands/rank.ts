/** Matching what the operator typed against the command catalog. */

import type { Command, CommandGroup } from "./model";

/** Commands matching `query`, best first; an empty query is the whole catalog. Buckets are
 *  exclusive, so a command counts once, by its strongest field. */
export function rankCommands(query: string, commands: Command[]): Command[] {
  const q = query.trim().toLowerCase();
  if (!q) return commands;
  const byPrefix: Command[] = [];
  const byQualifiedPrefix: Command[] = [];
  const byName: Command[] = [];
  const byQualified: Command[] = [];
  const byTitle: Command[] = [];
  const byDescription: Command[] = [];
  for (const command of commands) {
    const name = command.name.toLowerCase();
    // In buckets of its own: every skill's qualified name starts with `skill`, which would
    // otherwise crowd out a command actually called `skill`.
    const qualified = command.qualifiedName.toLowerCase();
    if (name.startsWith(q)) byPrefix.push(command);
    else if (qualified.startsWith(q)) byQualifiedPrefix.push(command);
    else if (name.includes(q)) byName.push(command);
    else if (qualified.includes(q)) byQualified.push(command);
    else if (command.title.toLowerCase().includes(q)) byTitle.push(command);
    else if (command.description.toLowerCase().includes(q))
      byDescription.push(command);
  }
  return [
    ...byPrefix,
    ...byQualifiedPrefix,
    ...byName,
    ...byQualified,
    ...byTitle,
    ...byDescription,
  ];
}

export interface RankedGroup {
  id: string;
  label: string;
  commands: Command[];
}

/** The ranked commands under their headings, without the empty ones. Headings keep the
 *  backend's order, so they don't jump around while the operator types. */
export function groupCommands(
  commands: Command[],
  groups: CommandGroup[],
): RankedGroup[] {
  return [...groups]
    .sort((a, b) => a.order - b.order)
    .map((group) => ({
      id: group.id,
      label: group.label,
      commands: commands.filter((command) => command.group === group.id),
    }))
    .filter((group) => group.commands.length > 0);
}

/** The name this command is invoked by, in the field and on the wire: the qualified one
 *  when another source outranks it, so the transcript names the command that really ran. */
export function invocationName(command: Command): string {
  return command.shadowedBy ? command.qualifiedName : command.name;
}

/** `text` begins with `token` as a whole word, so `/review` doesn't open `/reviewer`. The
 *  backend asks the same of an edited message (`turn_stamps._opens_with`). */
export const opensWith = (text: string, token: string): boolean =>
  text.startsWith(token) &&
  (text.length === token.length || /\s/.test(text[token.length]!));

/** The `/name` a sent message opens with, when that is the command it was sent with. The
 *  text may name it bare where the stamp is qualified. */
export function sentToken(
  text: string,
  command: string | undefined,
): string | undefined {
  if (!command) return undefined;
  const bare = command.slice(command.lastIndexOf(":") + 1);
  return [`/${command}`, `/${bare}`].find((token) => opensWith(text, token));
}

/** The command a message names by typing it in full at its very head, bare or qualified, or
 *  null. A bare name belongs to the row that won it, never to one it shadows. */
export function resolveTyped(
  text: string,
  commands: Command[],
): { command: Command; name: string } | null {
  const typed = text.trimStart();
  if (!typed.startsWith("/")) return null;
  const token = typed.slice(1).split(/\s/, 1)[0]!;
  if (!token) return null;
  const command = commands.find(
    (c) => invocationName(c) === token || c.qualifiedName === token,
  );
  return command ? { command, name: token } : null;
}
