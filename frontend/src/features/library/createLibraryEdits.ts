import { createSignal, createStore } from "solid-js";
import { isApiError } from "~/lib/api";
import { toast } from "~/ui";
import { failureText } from "./model";

export interface LibraryEditSource {
  /** The first file is the item's own markdown file. */
  files: { path: string }[];
  /** Persist one file's full text. Throws the backend's rejection. */
  saveFile?: (path: string, text: string) => Promise<void>;
  /** Resolves false when the operator declined. */
  onDeleteFile?: (path: string) => Promise<boolean>;
  onAddFile?: (relpath: string) => Promise<void>;
  /** Unsaved edits made outside the files (the agent's model). */
  extraDirty?: boolean;
  saveExtra?: () => Promise<void>;
  resetExtra?: () => void;
}

/** Why a save was refused, shaped for the line under the path header. */
function saveMessage(err: unknown): string {
  if (isApiError(err) && err.field)
    return `Couldn't save: ${err.field}: ${err.detail}`;
  return failureText("Couldn't save", err);
}

/** The editing state of a read view: each file's unsaved text, and what Save,
 *  Cancel and the file actions do to it. */
export function createLibraryEdits(source: LibraryEditSource) {
  const [editing, setEditing] = createSignal(false);
  const [drafts, setDrafts] = createStore<Record<string, string>>({});
  const [saved, setSaved] = createStore<Record<string, string>>({});
  const [version, setVersion] = createSignal(0);
  const [error, setError] = createSignal<string | null>(null);
  const [busy, setBusy] = createSignal(false);

  const dirtyPaths = () =>
    Object.keys(drafts).filter((p) => drafts[p] !== saved[p]);
  const dirty = () => dirtyPaths().length > 0 || Boolean(source.extraDirty);

  function start(): void {
    setEditing(true);
    setError(null);
  }

  function clearDrafts(): void {
    setDrafts((d) => {
      for (const path of Object.keys(d)) delete d[path];
    });
  }

  function cancel(): void {
    clearDrafts();
    source.resetExtra?.();
    setError(null);
    setEditing(false);
  }

  /** Drops the edits and reloads the files, after something else rewrote them. */
  function discard(): void {
    cancel();
    setVersion((n) => n + 1);
  }

  async function save(): Promise<void> {
    if (!dirty() || busy()) return;
    setBusy(true);
    setError(null);
    const main = source.files[0]?.path;
    // The item's own file first: a bad name or frontmatter stops the save
    // before any bundle file is touched.
    const paths = [
      ...dirtyPaths().filter((p) => p === main),
      ...dirtyPaths().filter((p) => p !== main),
    ];
    try {
      for (const path of paths) await source.saveFile?.(path, drafts[path]);
      await source.saveExtra?.();
    } catch (err) {
      setError(saveMessage(err));
      setBusy(false);
      return;
    }
    clearDrafts();
    setVersion((n) => n + 1);
    setEditing(false);
    setBusy(false);
    toast.success("Saved");
  }

  async function addFile(relpath: string): Promise<boolean> {
    try {
      await source.onAddFile?.(relpath);
    } catch (err) {
      setError(failureText(`Couldn't add ${relpath}`, err));
      return false;
    }
    setError(null);
    setVersion((n) => n + 1);
    return true;
  }

  async function deleteFile(path: string): Promise<void> {
    try {
      if (!(await source.onDeleteFile?.(path))) return;
    } catch (err) {
      setError(failureText(`Couldn't delete ${path}`, err));
      return;
    }
    setError(null);
    setDrafts((d) => {
      delete d[path];
    });
    setVersion((n) => n + 1);
  }

  const onDraft = (path: string, text: string): void => {
    setDrafts((d) => {
      d[path] = text;
    });
  };
  const onLoaded = (path: string, text: string): void => {
    setSaved((s) => {
      s[path] = text;
    });
  };

  return {
    editing,
    drafts,
    version,
    error,
    busy,
    dirty,
    start,
    cancel,
    discard,
    save,
    addFile,
    deleteFile,
    onDraft,
    onLoaded,
  };
}
