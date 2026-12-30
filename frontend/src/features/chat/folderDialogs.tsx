import { createSignal } from "solid-js";
import { Checkbox, confirm, Input, toast } from "~/ui";
import { folderNotice, setFolderNotice } from "~/lib/stores/folderNotice";
import { couldnt } from "./couldnt";

/** Warn that a folder's files are worked on in place, unless the operator turned that off.
 *  Resolves false when they back out. */
export async function askFolderNotice(): Promise<boolean> {
  if (!folderNotice()) return true;
  const [off, setOff] = createSignal(false);
  let silence = false;
  const go = await confirm({
    title: "Talos will work on your real files",
    detail:
      "Changes happen in place, and deleted or overwritten files can't be recovered. Make a copy of the folder first.",
    confirmLabel: "Choose folder",
    content: () => (
      <Checkbox
        label="Don't show this again"
        checked={off()}
        onChange={(on) => {
          silence = on;
          setOff(on);
        }}
      />
    ),
  });
  if (go && silence) setFolderNotice(false);
  return go;
}

/** Say why the computer's folder window didn't open, and offer to type a path instead. */
export function offerTyping(err: unknown, type: () => void): void {
  toast.error(couldnt("open the folder window", err), {
    duration: 10_000,
    action: { label: "Type a path", onClick: type, outlivesLock: false },
  });
}

/** Ask for a folder by its path, starting from `typed`. Resolves null when cancelled. */
export async function askFolderPath(typed = ""): Promise<string | null> {
  const [path, setPath] = createSignal(typed);
  let entered = typed;
  const go = await confirm({
    title: "Add a folder",
    detail: "The folder has to be on the computer Hephaestus runs on.",
    confirmLabel: "Add folder",
    content: () => (
      <Input
        label="Full path"
        placeholder="/home/you/Pictures"
        value={path()}
        onInput={(e) => {
          entered = e.currentTarget.value;
          setPath(entered);
        }}
        autocomplete="off"
        spellcheck={false}
        autofocus
      />
    ),
  });
  return go ? entered.trim() : null;
}
