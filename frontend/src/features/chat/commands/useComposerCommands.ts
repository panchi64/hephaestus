/**
 * Binding the `/` menu to the room: the rows, and what picking one means.
 *
 * - A **prompt** command completes the token. The send carries `{name, argument}` and the
 *   backend expands it.
 * - An **action** command fires a relay the room already owns and sends no message.
 *
 * Which commands are on offer is the backend's decision; nothing is filtered here.
 */

import { createMemo, createSignal } from "solid-js";
import type {
  ComposerMenuGroup,
  ComposerMenuItem,
  ComposerTrigger,
  PickMode,
} from "~/ui";
import { createSettled } from "~/lib/settled";
import { useCommands } from "./data";
import { rowId, toItem } from "./menuItem";
import type { Command, CommandActionId, CommandInvocation } from "./model";
import {
  groupCommands,
  invocationName,
  opensWith,
  rankCommands,
  resolveTyped,
} from "./rank";

/** The handlers the room's existing controls call. */
export interface CommandActions {
  compact: (focus?: string) => void;
  fork: () => void;
  retitle: () => void;
  newThread: () => void;
  setPermissionLevel: (level: string) => void;
}

/** What a send turns out to be. `acted`: the text was an action such as `/level auto`, whose
 *  relay has run, and there is nothing to say to the model. */
export type SendIntent =
  { kind: "message"; command: CommandInvocation | null } | { kind: "acted" };

export interface ComposerCommands {
  /** Rows for the Composer's menu, already ranked and grouped. */
  groups: () => ComposerMenuGroup[];
  /** A `/` is being typed and the catalog hasn't arrived. */
  loading: () => boolean;
  /** The Composer reports the token here; `null` closes the menu. */
  onQuery: (token: { trigger: ComposerTrigger; query: string } | null) => void;
  /** Completion text for a command, null when the row acted at once, or undefined when the
   *  row has left the list, which must not clear the draft. */
  onPick: (item: ComposerMenuItem, how: PickMode) => string | null | undefined;
  /** The `/name` at the head of a draft, when it is exactly a command's. */
  invoked: (text: string) => string | undefined;
  /** What sending `text` is, from the picked command or else the one it names. Clears the
   *  pick either way. */
  consume: (text: string) => SendIntent;
  /** Drop a picked command. */
  clear: () => void;
  /** Every command on offer here, unranked; empty until the catalog has loaded. */
  all: () => readonly Command[];
}

export function createComposerCommands(
  conversationId: () => string | null,
  projectId: () => string | null,
  actions: CommandActions,
): ComposerCommands {
  const read = createSettled(useCommands(conversationId, projectId));
  const catalog = read.value;
  const [query, setQuery] = createSignal<string | null>(null);
  // The whole command, because the catalog may have been read again by the time it is sent.
  const [pending, setPending] = createSignal<{
    command: Command;
    name: string;
  } | null>(null);

  const matched = createMemo(() => {
    const q = query();
    const loaded = catalog();
    if (q === null || !loaded) return null;
    return {
      commands: rankCommands(q, loaded.commands),
      groups: loaded.groups,
    };
  });

  const groups = (): ComposerMenuGroup[] => {
    const hit = matched();
    if (!hit) return [];
    return groupCommands(hit.commands, hit.groups).map((group) => ({
      id: group.id,
      label: group.label,
      items: group.commands.map(toItem),
    }));
  };

  const find = (id: string): Command | undefined =>
    matched()?.commands.find((command) => rowId(command) === id);

  /** The relay for an action that needs no argument. The backend may name one this build
   *  doesn't know, which does nothing. */
  const relay = (id: CommandActionId | null): (() => void) | undefined => {
    switch (id) {
      case "compact":
        return () => actions.compact();
      case "fork":
        return actions.fork;
      case "retitle":
        return actions.retitle;
      case "new-thread":
        return actions.newThread;
      default:
        return undefined;
    }
  };

  /** Against the whole catalog: a typed command is sent with the menu shut. */
  const typed = (text: string) => {
    const loaded = catalog();
    return loaded ? resolveTyped(text, loaded.commands) : null;
  };

  return {
    groups,
    loading: () => query() !== null && !catalog() && !read.failed(),
    // `@` belongs to the file menu; null keeps one menu open at a time.
    onQuery: (token) => {
      setQuery(token?.trigger === "/" ? token.query : null);
    },
    invoked: (text) => {
      const hit = typed(text);
      return hit ? `/${hit.name}` : undefined;
    },
    onPick: (item, how) => {
      const command = find(item.id);
      if (!command) return undefined;
      const name = invocationName(command);
      const run =
        command.kind === "action" && how === "pick"
          ? relay(command.actionId)
          : undefined;
      if (run) {
        run();
        return null;
      }
      // An action lands here when it takes an argument or was completed with Tab: the send
      // fires it.
      setPending({ command, name });
      return name;
    },
    consume: (text) => {
      const picked = pending();
      setPending(null);
      const typedText = text.trimStart();
      // The text is the turn of record: a pick counts only while the message still names it.
      const staged =
        picked && opensWith(typedText, `/${picked.name}`)
          ? picked
          : typed(text);
      if (!staged) return { kind: "message", command: null };
      const argument = typedText.slice(staged.name.length + 1).trim();
      if (staged.command.kind === "action") {
        if (staged.command.actionId === "permission-level" && argument) {
          actions.setPermissionLevel(argument);
        } else if (staged.command.actionId === "compact") {
          // Text after it is what the summary should keep.
          actions.compact(argument || undefined);
        } else {
          relay(staged.command.actionId)?.();
        }
        return { kind: "acted" };
      }
      return { kind: "message", command: { name: staged.name, argument } };
    },
    clear: () => setPending(null),
    all: () => catalog()?.commands ?? [],
  };
}
