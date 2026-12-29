import { createSignal, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Panel, toast, errorText, type HeaderReadout } from "~/ui";
import { createInFlight } from "~/lib/inFlight";
import { createSettled } from "~/lib/settled";
import type { ComposeStart } from "../compose";
import {
  markMessage,
  syncFolder,
  useEmailFolders,
  useEmailMessages,
  useEmailSpam,
} from "../data";
import { foldersCollapsed } from "../folderColumn";
import { inboxFolderId } from "../folders";
import type { EmailMessage } from "../model";
import { FolderColumn, FolderMenu, type FolderListProps } from "./Folders";
import { MessageList } from "./MessageList";
import { ReadingPane } from "./ReadingPane";

export interface MailboxProps {
  accountId: string;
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
  /** The folders being read again. */
  const syncing = createInFlight();

  const folders = useEmailFolders(() => props.accountId);
  const settledFolders = createSettled(folders);
  const folderId = () =>
    pickedFolderId() ||
    inboxFolderId(settledFolders.value() ?? [], props.accountId);
  const messages = useEmailMessages(() => props.accountId, folderId);
  const spam = useEmailSpam(() => props.accountId);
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
  };
  /** What the message list is showing, which the closed column no longer says. */
  const listName = () =>
    spamView()
      ? "Spam flagged"
      : (settledFolders.value()?.find(({ id }) => id === folderId())?.name ??
        "Messages");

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
          class="flex min-h-0 flex-1 flex-col"
        >
          <div class="min-h-0 flex-1 overflow-y-auto">
            <Show
              when={spamView()}
              fallback={
                <MessageList
                  messages={messages}
                  selectedId={messageId()}
                  emptyMessage="No messages"
                  emptyHint="This folder is empty."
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
          </div>
        </Panel>
      </section>

      <section
        class={[
          "min-h-0 min-w-0 flex-1 flex-col gap-4 md:flex",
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
    </div>
  );
}
