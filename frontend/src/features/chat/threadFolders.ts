/**
 * The folders of the thread a composer writes to: those staged for a new thread, or those an
 * existing one has. Adding runs the notice, then the computer's own folder window. A path is
 * typed only when the operator asks to.
 */

import { createMemo, createSignal, type Accessor } from "solid-js";
import {
  errorText,
  toast,
  type ComposerFolder,
  type ComposerFoldersApi,
} from "~/ui";
import { chooseFolder, closeChooser } from "~/lib/hostPicker";
import { createSettled } from "~/lib/settled";
import type { StagedFolder } from "~/lib/stores/stagedFolders";
import { couldnt } from "./couldnt";
import {
  addFolder,
  checkFolder,
  fetchFolders,
  removeFolder,
  setFolderAccess,
  type ThreadFolderList,
} from "./data/folders";
import { askFolderNotice, askFolderPath, offerTyping } from "./folderDialogs";

export interface ThreadFoldersOptions {
  /** Null for a thread not created yet, whose folders are the staged ones. */
  conversationId: Accessor<string | null>;
  /** Which new thread a null id is, where there can be more than one. */
  visit?: Accessor<unknown>;
  projectId?: Accessor<string | undefined>;
  staged: Accessor<readonly StagedFolder[]>;
  setStaged: (folders: readonly StagedFolder[]) => void;
  /** The thread or one of its agents is running, so taking access away stops it. */
  working: Accessor<boolean>;
  asks?: FolderAsks;
}

/** What the operator is asked on the way to a folder; the real dialogs unless a test answers. */
export interface FolderAsks {
  choose: () => Promise<string | null>;
  close: () => void;
  notice: () => Promise<boolean>;
  path: (typed?: string) => Promise<string | null>;
}

const DIALOGS: FolderAsks = {
  choose: chooseFolder,
  close: closeChooser,
  notice: askFolderNotice,
  path: askFolderPath,
};

/** The thread a folder was asked for: an existing one, or one visit to a new one. */
interface Destination {
  id: string | null;
  visit: unknown;
}

export function createThreadFolders(
  options: ThreadFoldersOptions,
): ComposerFoldersApi {
  const { conversationId, staged, setStaged, asks = DIALOGS } = options;
  // Tagged with their thread: on a switch the settled read is still the last thread's.
  const [written, setWritten] = createSignal<{
    id: string;
    list: ThreadFolderList;
  } | null>(null);
  const read = createSettled(
    createMemo(async () => {
      const id = conversationId();
      if (id === null) return undefined;
      // The composer works without its folders listed; the next change reads them again.
      const list = await fetchFolders(id).catch(() => undefined);
      return list && { id, list };
    }),
  );
  const items = createMemo((): ComposerFolder[] => {
    const id = conversationId();
    if (id === null) return staged().map((f) => ({ ...f, id: f.path }));
    const latest = [written(), read.value()].find((r) => r?.id === id);
    return (latest?.list.folders ?? []).map((f) => ({ ...f, id: f.projectId }));
  });

  const [choosing, setChoosing] = createSignal(false);
  /** The add in progress. The operator can open another thread while the folder window is up,
   *  so what they choose goes to the thread they asked from. */
  let asking: Destination | null = null;

  const here = (): Destination => ({
    id: conversationId(),
    visit: options.visit?.(),
  });

  const stage = async (to: Destination, path: string): Promise<void> => {
    const found = await checkFolder(path, staged(), options.projectId?.());
    const now = here();
    if (now.id !== null || now.visit !== to.visit)
      toast.info(`${found.name} wasn't added. Its new thread is closed`);
    else if (found.covered) toast.info(`${found.name} is already added`);
    else
      setStaged([
        ...staged(),
        { path: found.path, name: found.name, writable: true },
      ]);
  };

  const attach = async (id: string, path: string): Promise<void> => {
    const list = await addFolder(id, path);
    if (id === conversationId()) setWritten({ id, list });
    if (!list.changed) toast.info("The thread already has that folder");
  };

  /** Resolves false when the folder was refused, having said why. */
  const give = async (to: Destination, path: string): Promise<boolean> => {
    try {
      await (to.id === null ? stage(to, path) : attach(to.id, path));
      return true;
    } catch (err) {
      toast.error(errorText(err));
      return false;
    }
  };

  const type = async (to: Destination, typed = ""): Promise<void> => {
    asking = null;
    setChoosing(false);
    const path = await asks.path(typed);
    if (path && !(await give(to, path))) await type(to, path);
  };

  const add = async (): Promise<void> => {
    if (asking) return;
    const mine = (asking = here());
    try {
      if (!(await asks.notice())) return;
      setChoosing(true);
      let path: string | null = null;
      try {
        path = await asks.choose();
      } catch (err) {
        if (mine === asking) offerTyping(err, () => void type(mine));
      }
      if (mine !== asking) return;
      setChoosing(false);
      if (path) await give(mine, path);
    } finally {
      if (mine === asking) asking = null;
    }
  };

  const typeInstead = (): void => {
    const to = asking ?? here();
    if (asking) asks.close();
    void type(to);
  };

  const change = async (
    what: string,
    act: (id: string) => Promise<ThreadFolderList>,
  ): Promise<void> => {
    const id = conversationId();
    if (id === null) return;
    try {
      const list = await act(id);
      setWritten({ id, list });
    } catch (err) {
      toast.error(couldnt(what, err));
    }
  };

  const setWritable = (folder: ComposerFolder, writable: boolean): void => {
    if (conversationId() === null)
      return setStaged(
        staged().map((f) => (f.path === folder.path ? { ...f, writable } : f)),
      );
    const stop = !writable && options.working();
    void change(`change ${folder.name}`, (id) =>
      setFolderAccess(id, folder.id, writable, stop),
    );
  };

  const remove = (folder: ComposerFolder): void => {
    if (conversationId() === null)
      return setStaged(staged().filter((f) => f.path !== folder.path));
    const stop = options.working();
    void change(`remove ${folder.name}`, (id) =>
      removeFolder(id, folder.id, stop),
    );
  };

  return {
    items,
    add: () => void add(),
    choosing,
    typeInstead,
    setWritable,
    remove,
    stops: options.working,
  };
}
