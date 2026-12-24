import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, EmptyState, Page, Resource, type HeaderReadout } from "~/ui";
import { createSettled } from "~/lib/settled";
import { ComposeDrawer } from "../components/ComposeDrawer";
import { Mailbox } from "../components/Mailbox";
import { newMessage, type ComposeStart } from "../compose";
import { refreshMail, useEmailAccounts } from "../data";

export function EmailInboxScreen(): JSX.Element {
  const accounts = useEmailAccounts();
  const settled = createSettled(accounts);
  const [pickedAccountId, setPickedAccountId] = createSignal("");
  const [compose, setCompose] = createSignal<ComposeStart | null>(null);
  const [sidebarOpen, setSidebarOpen] = createSignal(false);
  /** The open mailbox's readouts, while there is one. */
  const [mailbox, setMailbox] = createSignal<() => HeaderReadout[]>();

  const accountId = () => pickedAccountId() || (settled.value()?.[0]?.id ?? "");
  // Nothing to compose from or browse until an account is known.
  const hasAccounts = () => !settled.failed() && accountId() !== "";

  return (
    <Page
      title="Email"
      readouts={mailbox()?.() ?? []}
      actions={
        <Show when={hasAccounts()}>
          <Button
            variant="ghost"
            leading="mail"
            class="lg:hidden"
            onClick={() => setSidebarOpen(true)}
          >
            Accounts
          </Button>
          <Button
            variant="primary"
            leading="plus"
            onClick={() => setCompose(newMessage(accountId()))}
          >
            Compose
          </Button>
        </Show>
      }
    >
      <Resource
        data={accounts}
        errorMessage="Couldn't load your mail accounts"
        onRetry={refreshMail}
        isEmpty={(list) => list.length === 0}
        empty={
          <EmptyState
            icon="mail"
            message="No mail accounts"
            hint="Email shows the inbox of a connected mail account, and none is connected. There is no screen for adding one yet."
          />
        }
      >
        {(list) => (
          <Mailbox
            accounts={list}
            accountId={pickedAccountId() || list()[0].id}
            onAccountSelect={(account) => setPickedAccountId(account.id)}
            sidebarOpen={sidebarOpen()}
            onSidebarClose={() => setSidebarOpen(false)}
            onReply={setCompose}
            onReadouts={(read) => setMailbox(() => read)}
          />
        )}
      </Resource>

      <Show when={compose()} keyed>
        {(start) => (
          <ComposeDrawer start={start} onClose={() => setCompose(null)} />
        )}
      </Show>
    </Page>
  );
}
