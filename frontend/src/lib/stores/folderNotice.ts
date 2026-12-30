/** Whether adding a folder first warns that Talos works on the real files, kept per browser. */

import { createSignal } from "solid-js";
import { readLS, removeLS, writeLS } from "~/lib/storage";

const KEY = "heph.folder-notice-off";

const [folderNotice, setShown] = createSignal(readLS(KEY) === null);

export { folderNotice };

export function setFolderNotice(on: boolean): void {
  if (on) removeLS(KEY);
  else writeLS(KEY, "1");
  setShown(on);
}
