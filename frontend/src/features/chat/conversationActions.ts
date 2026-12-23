/**
 * Actions on a whole thread. A thread with a live run is not deleted, since aborting the local
 * SSE doesn't stop the run, so the menus disable the row instead.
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

/** Threads being retitled: keyed by thread so the throbber doesn't follow the room, and
 *  module-level because a retitle outlives the menu that started it. */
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

/** Confirm and delete a thread; true only when it is gone. Callers keep the row disabled
 *  while the thread has a live run. */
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
  showBrowser: () => void;
  /** The open thread's changed files differ now. */
  onFilesPutBack: () => void;
  /** The thread deleted, which the operator may have left while it was. */
  onDeleted: (conversationId: string) => void;
  /** Goes to a thread: the fork just made. */
  openThread: (conversationId: string) => void;
}

export interface ConversationActions {
  /** True while the open thread is being retitled. */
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
    // The in-flight guard is shared with the rail's menu, not held here.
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
      deps.onFilesPutBack();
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
