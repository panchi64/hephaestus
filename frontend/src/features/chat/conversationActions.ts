/**
 * What the operator can do to the *thread*, as opposed to a turn inside it: retitle, fork,
 * copy, open the thread's browser, put a turn's files back, and the two deletes.
 *
 * The exported `retitleConversation` / `deleteConversationFlow` take an id, so the rail's
 * per-row menu can act on a thread that isn't open. `createConversationActions` wraps them
 * for the room, adding what is about the room: the retitle throbber and restaging the
 * composer once the open thread is gone.
 *
 * A delete also removes the image uploads it leaves unreferenced; the backend decides
 * which, since an image may still be attached elsewhere.
 *
 * A thread with a live run is not deleted: aborting the local SSE does not stop the run
 * server-side. The menus disable the row ("Stop the turn first") instead.
 */

import { createSignal, type Accessor } from "solid-js";
import { confirm, copyToClipboard, toast } from "~/ui";
import { couldnt } from "./couldnt";
import { buildConversationTranscript } from "./transcriptExport";
import {
  deleteConversation,
  forkConversation,
  openBrowser,
  regenerateTitle,
} from "./data";
import type { BrowserState } from "./browserState";
import type { ChatMessage } from "./model";
import { askPutBack } from "./askRestore";
import { fetchTurnChanges, putBackTurn } from "./data/putBack";
import { putBackSummary } from "./putBack";
import { threadToast } from "./whileShown";

function confirmDelete(title: string, detail: string): Promise<boolean> {
  return confirm({ title, detail, confirmLabel: "Delete", tone: "alert" });
}

/** The threads whose titles the backend is naming right now. Keyed by thread rather than
 *  held by the room, so the throbber stays on the thread being named whichever thread is
 *  open, and module-level because a retitle outlives the menu that started it. */
const [retitlingIds, setRetitlingIds] = createSignal<ReadonlySet<string>>(
  new Set(),
);

function markRetitling(conversationId: string, active: boolean): void {
  setRetitlingIds((prev) => {
    const next = new Set(prev);
    if (active) next.add(conversationId);
    else next.delete(conversationId);
    return next;
  });
}

/** True while *this* thread is being named. Null (a staged thread) is never naming. */
export function isRetitling(conversationId: string | null): boolean {
  return conversationId !== null && retitlingIds().has(conversationId);
}

/** Regenerate a thread's title. Resolves once the backend has answered; any surface
 *  showing that thread reads `isRetitling(id)` for the in-flight indicator. */
export async function retitleConversation(
  conversationId: string,
): Promise<void> {
  if (isRetitling(conversationId)) return;
  markRetitling(conversationId, true);
  try {
    await regenerateTitle(conversationId);
    toast.success("Title regenerated");
  } catch (err) {
    threadToast(conversationId).error(couldnt("regenerate the title", err));
  } finally {
    markRetitling(conversationId, false);
  }
}

/** Confirm and delete a thread. Resolves true only when it is actually gone, so a
 *  caller can decide what to reseat *after* the operator has agreed rather than
 *  before. Callers keep the row disabled while the thread has a live run. */
export async function deleteConversationFlow(
  conversationId: string,
): Promise<boolean> {
  const ok = await confirmDelete(
    "Delete this thread?",
    "This permanently deletes the thread, its history and its images.",
  );
  if (!ok) return false;
  try {
    await deleteConversation(conversationId);
    toast.success("Thread deleted");
    return true;
  } catch (err) {
    threadToast(conversationId).error(couldnt("delete the thread", err));
    return false;
  }
}

export interface ConversationActionDeps {
  /** The open thread, or null when the composer is staging a new one. */
  conversationId: () => string | null;
  /** The transcript, for the clipboard export. */
  messages: ChatMessage[];
  /** The name the export gives the agent's turns. */
  speaker: () => string;
  /** Whether a turn is in flight, which switches off every act that rewrites or
   *  removes the thread. */
  sending: () => boolean;
  /** Resolves whether the message is gone; a failure has already been reported. */
  removeMessage: (
    messageId: string,
    conversationId: string,
  ) => Promise<boolean>;
  /** The thread's browser, which an open marks as running. */
  browser: BrowserState;
  /** Put the browser panel on screen. */
  showBrowser: () => void;
  /** The thread deleted, which the operator may have left while it was. */
  onDeleted: (conversationId: string) => void;
  /** Goes to a thread: the fork just made. */
  openThread: (conversationId: string) => void;
}

export interface ConversationActions {
  /** True while *the open thread's* title is being regenerated — the header's
   *  throbber. Scoped to the conversation, so leaving mid-retitle takes the throbber
   *  with it rather than stamping it on whatever thread is opened next. */
  retitling: Accessor<boolean>;
  retitle: () => Promise<void>;
  fork: (messageId: string) => Promise<void>;
  /** Show this thread's agent browser in the panel, starting it first if it is not
   *  running. */
  openBrowser: () => Promise<void>;
  removeConversation: () => Promise<void>;
  removeMessage: (messageId: string) => Promise<void>;
  copyTranscript: () => void;
  /** Put back what the turn holding this message changed in the project folders. */
  putBack: (messageId: string) => Promise<void>;
}

export function createConversationActions(
  deps: ConversationActionDeps,
): ConversationActions {
  const retitling = () => isRetitling(deps.conversationId());

  async function retitle(): Promise<void> {
    const id = deps.conversationId();
    if (!id) return;
    // The registry owns the in-flight guard as well as the indicator — a second press
    // from the rail's menu, on the same thread, must be the same no-op as a second
    // press from this menu.
    await retitleConversation(id);
  }

  /** Start a thread carrying the history up to this turn, and go to it unless the operator
   *  has gone elsewhere meanwhile. The source thread is untouched. */
  async function fork(messageId: string): Promise<void> {
    const id = deps.conversationId();
    if (!id || deps.sending()) return;
    try {
      const forked = await forkConversation(id, messageId);
      if (deps.conversationId() === id) {
        deps.openThread(forked);
        toast.success("Forked into a new thread");
      } else
        toast.success("Forked into a new thread", {
          action: {
            label: "Open",
            onClick: () => deps.openThread(forked),
            outlivesLock: false,
          },
        });
    } catch (err) {
      threadToast(id).error(couldnt("fork this thread", err));
    }
  }

  /** Show the thread's browser in the panel, so the operator can log in or land on a page
   *  before handing the thread on. A session already running is only shown. */
  async function open(): Promise<void> {
    const id = deps.conversationId();
    if (!id) return;
    if (!deps.browser.active()) {
      try {
        await openBrowser(id);
      } catch (err) {
        threadToast(id).error(couldnt("open the browser", err));
        return;
      }
      // Both below are the open thread's, which may be another by now.
      if (deps.conversationId() !== id) return;
      deps.browser.opened();
    }
    deps.showBrowser();
  }

  async function removeConversation(): Promise<void> {
    const id = deps.conversationId();
    if (!id || deps.sending()) return;
    if (await deleteConversationFlow(id)) deps.onDeleted(id);
  }

  async function removeMessage(messageId: string): Promise<void> {
    const id = deps.conversationId();
    if (!id || deps.sending()) return;
    const ok = await confirmDelete(
      "Delete this message?",
      "This permanently deletes it, everything after it, and their images.",
    );
    if (!ok) return;
    if (await deps.removeMessage(messageId, id))
      toast.success("Message deleted");
  }

  async function putBack(messageId: string): Promise<void> {
    const id = deps.conversationId();
    if (!id || deps.sending()) return;
    try {
      const changes = await fetchTurnChanges(id, messageId);
      if (changes.projects.length === 0) {
        toast.info("This turn changed no files in your projects.");
        return;
      }
      if (!(await askPutBack(id, changes))) return;
      const result = await putBackTurn(id, messageId);
      threadToast(id).success(putBackSummary(result));
    } catch (err) {
      threadToast(id).error(couldnt("put this turn back", err));
    }
  }

  return {
    retitling,
    retitle,
    fork,
    openBrowser: open,
    removeConversation,
    removeMessage,
    putBack,
    copyTranscript: () =>
      copyToClipboard(
        buildConversationTranscript(deps.messages, deps.speaker()),
        "Thread",
      ),
  };
}
