import type { Upload } from "~/features/uploads/model";

/** What an attachment's chip reads when its file isn't an image to show. Deleting an upload
 *  detaches it from its messages, so an id the loaded list lacks came from a backup restored
 *  without its uploads. `listed` is false when the list itself couldn't be loaded. */
export function attachmentLabel(
  upload: Upload | undefined,
  listed: boolean,
): { name: string; failed: boolean } {
  if (upload) return { name: upload.name, failed: false };
  return listed
    ? { name: "Not in this backup", failed: false }
    : { name: "Couldn't load this file", failed: true };
}
