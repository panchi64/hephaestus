/**
 * Parks the first message of a thread started elsewhere until the room seats it. Taking it
 * clears it and it is memory-only, so neither a revisit nor a reload sends it again.
 */

import { createSignal } from "solid-js";
import type { ModelSelection } from "~/lib/stores/models";
import type { StagedFolder } from "~/lib/stores/stagedFolders";
import type { ComposerAttachment } from "~/ui";
import type { PermissionLevel } from "../model";
import type { CommandInvocation } from "../commands/model";

export interface FirstMessage {
  text: string;
  /** Null keeps the operator's current model. */
  model: ModelSelection | null;
  attachmentIds?: string[];
  /** The same files as the sending composer showed them, for its return if it is refused. */
  attachments?: ComposerAttachment[];
  folders?: readonly StagedFolder[];
  /** The `/` command `text` starts with; the literal token alone wouldn't mark it as one. */
  command?: CommandInvocation | null;
  /** Applied before the thread is created, so its first turn runs at this level. */
  permissionLevel?: PermissionLevel;
  /** Leave `text` in the composer for the operator to send. */
  unsent?: boolean;
}

let parked: FirstMessage | null = null;
const [revision, setRevision] = createSignal(0);

/** Rises when a message is parked, never when one is taken, so an effect can track it and
 *  take the message in the same run. */
export const firstMessageRevision = revision;

/** Park a message, or null to drop one that was never taken. */
export function parkFirstMessage(message: FirstMessage | null): void {
  parked = message;
  if (message) setRevision((n) => n + 1);
}

export function takeFirstMessage(): FirstMessage | null {
  const message = parked;
  parked = null;
  return message;
}
