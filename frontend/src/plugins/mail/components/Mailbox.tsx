import { createSignal, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  confirmThen,
  errorText,
  Panel,
  toast,
  type HeaderReadout,
} from "~/ui";
import { createInFlight } from "~/lib/inFlight";
import { createSettled } from "~/lib/settled";
import { usePoll } from "~/lib/usePoll";
import type { ComposeStart } from "../compose";
import {
  deleteLabel,
  markMessage,
  pollMessages,
  refreshFolders,
  syncFolder,
  useEmailFolders,
  useEmailLabels,
  useEmailMessages,
  useEmailSpam,
} from "../data";
import { foldersCollapsed } from "../folderColumn";
import { inboxFolderId } from "../folders";
import type { EmailLabel, EmailMessage, RenamedLabels } from "../model";
import { FolderColumn, FolderMenu, type FolderListProps } from "./Folders";
import { LabelDialog } from "./LabelDialog";
import { MessageList } from "./MessageList";
import { ReadingPane } from "./ReadingPane";

// A read lists new mail once a minute at most, and shows what the one before it had checked
// in the background.
const MESSAGE_POLL_MS = 30_000;
const FOLDER_POLL_MS = 120_000;

export interface MailboxProps {
  accountId: string;
  /** Nothing is read from its mail server unless asked for. */
  paused: boolean;
  onReply: (start: ComposeStart) => void;
  /** Hands the page header this mailbox's readouts, and takes them back on unmount. */
  onReadouts: (read: (() => HeaderReadout[]) | undefined) => void;
}

/** One account's folders, messages and open message. Mounted anew for each account, since
 *  the folder and message picked in one mean nothing in another. */
export function Mailbox(props: MailboxProps): JSX.Element {
  const [pickedFolderId, setPickedFolderId] = createSignal("");
  const [spamView, setSpamView] = createSignal(false);
  const [messageId, setMessageId] = createSignal<string | null>(null);
  /** The label being named: a new one when it holds none. */
  const [naming, setNaming] = createSignal<{ label?: EmailLabel } | null>(null);
  /** The folders being read again. */
  const syncing = createInFlight();

  const folders = useEmailFolders(() => props.accountId);
  const settledFolders = createSettled(folders);
  const folderId = () =>
    pickedFolderId() ||
    inboxFolderId(settledFolders.value() ?? [], props.accountId);
  const messages = useEmailMessages(() => props.accountId, folderId);
  const spam = useEmailSpam(() => props.accountId);
  const labels = useEmailLabels(() => props.accountId);
  const settledLabels = createSettled(labels);
  const allLabels = () => settledLabels.value()?.labels ?? [];
  const settledMessages = createSettled(messages);
  const settledSpam = createSettled(spam);

  // A count the backend hasn't answered for is unknown, never zero.
  const count = (
    read: typeof settledMessages,
    keep: (m: EmailMessage) => boolean,
  ): number | undefined =>
    read.failed() ? undefined : read.value()?.filter(keep).length;
  const unread = () => count(settledMessages, (m) => !m.read);
  const urgent = () => count(settledMessages, (m) => m.urgency === "high");
  const flagged = () => count(settledSpam, () => true);

  function show(folder: string, spamOnly: boolean): void {
    setPickedFolderId(folder);
    setSpamView(spamOnly);
    setMessageId(null);
  }

  function openMessage(message: EmailMessage): void {
    setMessageId(message.id);
    // The listing refreshes from the provider's answer, not a local guess.
    if (!message.read) {
      markMessage(message.id, { read: true }).catch((err: unknown) =>
        toast.error(`Couldn't mark the message as read: ${errorText(err)}`),
      );
    }
  }

  function refresh(): void {
    const { accountId } = props;
    const folder = folderId();
    syncing
      .run(folder, () => syncFolder(accountId, folder))
      .catch((err: unknown) =>
        toast.error(`Couldn't refresh the messages: ${errorText(err)}`),
      );
  }

  /** A rename can change the ids of a label and those under it, and the open list goes by one. */
  function followRename(renamed: RenamedLabels): void {
    const open = renamed[pickedFolderId()];
    if (open) setPickedFolderId(open.id);
  }

  async function removeLabel(label: EmailLabel): Promise<void> {
    const { accountId } = props;
    const removed = await confirmThen({
      title: `Delete "${label.name}"?`,
      detail: "The label comes off every email that has it. The emails stay.",
      confirmLabel: "Delete",
      tone: "alert",
      run: () => deleteLabel(accountId, label.id),
      failure: (err) => `Couldn't delete "${label.name}": ${errorText(err)}`,
    });
    if (removed && pickedFolderId() === label.id) show("", false);
  }

  const folderList: FolderListProps = {
    folders,
    get selectedFolderId() {
      return spamView() ? "" : folderId();
    },
    // A count that hasn't been read can't say there is no spam, so the row shows.
    get spam() {
      return flagged() === 0 ? undefined : { count: flagged() };
    },
    get spamSelected() {
      return spamView();
    },
    onFolderSelect: (folder) => show(folder.id, false),
    onSpamSelect: () => show("", true),
    labels: {
      labels,
      onSelect: (label) => show(label.id, false),
      onCreate: () => setNaming({}),
      onRename: (label) => setNaming({ label }),
      onDelete: (label) => void removeLabel(label),
    },
  };
  /** What the message list is showing, which the closed column no longer says. */
  const listName = () => {
    if (spamView()) return "Spam flagged";
    const listed = [...(settledFolders.value() ?? []), ...allLabels()];
    return listed.find(({ id }) => id === folderId())?.name ?? "Messages";
  };

  usePoll(pollMessages, MESSAGE_POLL_MS, { visibleOnly: true });
  usePoll(refreshFolders, FOLDER_POLL_MS, {
    visibleOnly: true,
    while: () => !props.paused,
  });

  onSettled(() => {
    props.onReadouts(() =>
      [
        { label: "Unread", value: unread() },
        { label: "Urgent", value: urgent() },
      ].filter((r) => r.value),
    );
    return () => props.onReadouts(undefined);
  });

  return (
    <div class="flex h-full min-h-0 gap-4">
      <Show when={!foldersCollapsed()}>
        <aside class="w-48 shrink-0 max-lg:hidden">
          <FolderColumn {...folderList} />
        </aside>
      </Show>

      {/* Below md the list and the open message take turns. */}
      <section
        class={[
          "min-h-0 min-w-0 flex-col md:flex md:w-72 md:flex-none md:shrink-0",
          messageId() ? "hidden" : "flex flex-1",
        ]}
      >
        <Panel
          label={listName()}
          meta={
            <>
              <Show when={spamView()}>
                <Button
                  variant="ghost"
                  size="sm"
                  leading="chevron-left"
                  aria-label="Back to inbox"
                  onClick={() => show("", false)}
                >
                  Inbox
                </Button>
              </Show>
              <Button
                variant="ghost"
                size="sm"
                leading="refresh"
                aria-label="Refresh messages"
                title="Refresh messages"
                pending={syncing.has(folderId())}
                onClick={refresh}
              />
              <div class={foldersCollapsed() ? undefined : "lg:hidden"}>
                <FolderMenu {...folderList} iconOnly={spamView()} />
              </div>
            </>
          }
          flush
          fill
          scroll
          class="max-h-full"
        >
          <Show
            when={spamView()}
            fallback={
              <MessageList
                messages={messages}
                selectedId={messageId()}
                emptyMessage="No messages"
                emptyHint={
                  props.paused
                    ? "This account is paused. Refresh to check this folder now."
                    : "This folder is empty."
                }
                onOpen={openMessage}
              />
            }
          >
            <MessageList
              messages={spam}
              selectedId={messageId()}
              emptyMessage="No spam flagged"
              onOpen={openMessage}
            />
          </Show>
        </Panel>
      </section>

      <section
        class={[
          "scrollbar-thin min-h-0 min-w-0 flex-1 flex-col gap-4 overflow-y-auto md:flex",
          messageId() ? "flex" : "hidden",
        ]}
      >
        <div class="md:hidden">
          <Button variant="ghost" size="sm" onClick={() => setMessageId(null)}>
            Back to messages
          </Button>
        </div>
        <ReadingPane messageId={messageId()} onReply={props.onReply} />
      </section>

      <Show when={naming()} keyed>
        {({ label }) => (
          <LabelDialog
            accountId={props.accountId}
            labels={allLabels()}
            label={label}
            onRenamed={followRename}
            onClose={() => setNaming(null)}
          />
        )}
      </Show>
    </div>
  );
}
