import { createSignal, onSettled, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Drawer,
  Panel,
  toast,
  errorText,
  type HeaderReadout,
} from "~/ui";
import { createSettled } from "~/lib/settled";
import type { ComposeStart } from "../compose";
import {
  markMessage,
  useEmailFolders,
  useEmailMessages,
  useEmailSpam,
} from "../data";
import { inboxFolderId } from "../folders";
import type { EmailAccount, EmailFolder, EmailMessage } from "../model";
import type { AccountTask } from "./AccountDialog";
import { AccountFolderRail } from "./AccountFolderRail";
import { MessageList } from "./MessageList";
import { ReadingPane } from "./ReadingPane";

export interface MailboxProps {
  accounts: Accessor<EmailAccount[]>;
  accountId: string;
  onAccountSelect: (account: EmailAccount) => void;
  onAccountTask: (task: AccountTask) => void;
  /** The small-screen accounts and folders drawer. */
  sidebarOpen: boolean;
  onSidebarClose: () => void;
  onReply: (start: ComposeStart) => void;
  /** Hands the page header this mailbox's readouts, and takes them back on unmount. */
  onReadouts: (read: (() => HeaderReadout[]) | undefined) => void;
}

export function Mailbox(props: MailboxProps): JSX.Element {
  const [pickedFolderId, setPickedFolderId] = createSignal("");
  const [spamView, setSpamView] = createSignal(false);
  const [messageId, setMessageId] = createSignal<string | null>(null);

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
    props.onSidebarClose();
  }

  function selectAccount(account: EmailAccount): void {
    show("", false);
    props.onAccountSelect(account);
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

  const rail = () => (
    <AccountFolderRail
      accounts={props.accounts}
      folders={folders}
      selectedAccountId={props.accountId}
      selectedFolderId={spamView() ? "" : folderId()}
      // A count that hasn't been read can't say there is no spam, so the row shows.
      spam={flagged() === 0 ? undefined : { count: flagged() }}
      spamSelected={spamView()}
      onAccountSelect={selectAccount}
      onAccountTask={(task) => {
        props.onSidebarClose();
        props.onAccountTask(task);
      }}
      // The picked folder and message were the removed account's own.
      onAccountRemoved={(account) => {
        if (account.id === props.accountId) show("", false);
      }}
      onFolderSelect={(folder: EmailFolder) => show(folder.id, false)}
      onSpamSelect={() => show("", true)}
    />
  );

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
    <>
      <Drawer
        dirty={false}
        open={props.sidebarOpen}
        onClose={() => props.onSidebarClose()}
        title="Accounts and folders"
        side="left"
      >
        {rail()}
      </Drawer>

      <div class="flex h-full min-h-0 gap-4">
        <aside class="hidden w-48 shrink-0 flex-col gap-4 lg:flex">
          {rail()}
        </aside>

        {/* Below md the list and the open message take turns. */}
        <section
          class={[
            "min-h-0 min-w-0 flex-col md:flex md:w-72 md:flex-none md:shrink-0",
            messageId() ? "hidden" : "flex flex-1",
          ]}
        >
          <Panel
            label={spamView() ? "Spam flagged" : "Messages"}
            meta={
              <Show when={spamView()}>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => show("", false)}
                >
                  Back to inbox
                </Button>
              </Show>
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
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setMessageId(null)}
            >
              Back to messages
            </Button>
          </div>
          <ReadingPane messageId={messageId()} onReply={props.onReply} />
        </section>
      </div>
    </>
  );
}
