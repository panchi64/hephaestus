/** A command as a row of the composer's menu. */

import type { ComposerMenuItem, IconName } from "~/ui";
import type { Command } from "./model";

/** The glyph each source has in Settings. A source this build doesn't know gets a dot. */
const ICONS: Record<string, IconName> = {
  action: "play",
  skill: "note",
  agent: "agents",
  workflow: "terminal",
  project: "folder",
};

/** The qualified name, which is unique across groups: `aria-activedescendant` points at it. */
export const rowId = (command: Command): string =>
  `cmd-${command.qualifiedName}`;

export function toItem(command: Command): ComposerMenuItem {
  return {
    id: rowId(command),
    icon: ICONS[command.group] ?? "dot",
    label: command.name,
    detail: command.description,
    meta: command.shadowedBy ? `also ${command.shadowedBy}` : undefined,
    hint: command.argumentHint ?? undefined,
  };
}
