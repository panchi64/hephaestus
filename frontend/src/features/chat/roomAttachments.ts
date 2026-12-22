/**
 * The room composer's files. Leaving a thread discards them, unless a refused message brought
 * them back: those stay with its text, in the draft it is kept under (`returnedDrafts.ts`).
 */

import { createEffect, onCleanup } from "solid-js";
import type { ComposerAttachment, ComposerAttachmentsApi } from "~/ui";
import { createComposerAttachments } from "~/features/uploads/data";
import type { MainChat } from "./mainChat";
import { keepReturnedFiles, takeReturnedFiles } from "./returnedDrafts";
import { isNamedInPlace } from "./stream/binding";

export interface RoomAttachments {
  attachments: ComposerAttachmentsApi;
  /** Add a refused message's files to the composer's. */
  receive: (files: ComposerAttachment[]) => void;
  /** Note how a message sent from this composer fared. When it is refused, the composer puts
   *  its own files back. */
  noteSend: (files: ComposerAttachment[], accepted: boolean) => void;
}

export function createRoomAttachments(
  chat: Pick<MainChat, "currentId" | "visit" | "draftKey" | "filing"> & {
    stream: Pick<MainChat["stream"], "conversationId">;
  },
): RoomAttachments {
  const attachments = createComposerAttachments(
    () => chat.filing() === "private",
  );
  // The upload ids a refused message brought back.
  const returned = new Set<string>();
  // The files on screen and the draft they go with. A plain copy: when the room is torn down
  // the signals can already name the next thread.
  let shown: { key: string; files: ComposerAttachment[] } | null = null;

  const noteSend = (files: ComposerAttachment[], accepted: boolean): void => {
    for (const { id } of files)
      if (accepted) returned.delete(id);
      else returned.add(id);
  };
  const receive = (files: ComposerAttachment[]): void => {
    if (!files.length) return;
    noteSend(files, false);
    attachments.restore([...attachments.snapshot(), ...files]);
  };
  const keep = (): void => {
    const files = shown?.files.filter((f) => f.status === "ready") ?? [];
    if (shown && files.some((f) => returned.has(f.id)))
      keepReturnedFiles(shown.key, files);
  };

  createEffect(
    () => ({
      id: chat.currentId(),
      visit: chat.visit().visit,
      bound: chat.stream.conversationId(),
      key: chat.draftKey(),
      files: attachments.snapshot(),
    }),
    (now, prev) => {
      const same =
        prev && now.id === prev.id && (now.id || now.visit === prev.visit);
      // A new thread taking its backend id is the same thread, and keeps files attached
      // during its first turn.
      if (same || isNamedInPlace(now.id, prev?.id, now.bound)) {
        shown = { key: now.key, files: now.files };
        return;
      }
      keep();
      returned.clear();
      attachments.clear();
      const files = takeReturnedFiles(now.key);
      shown = { key: now.key, files };
      if (!files.length) return;
      noteSend(files, false);
      attachments.restore(files);
    },
  );
  onCleanup(keep);

  return { attachments, receive, noteSend };
}
