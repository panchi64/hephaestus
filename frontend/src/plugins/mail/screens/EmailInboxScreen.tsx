import { useLocation, useNavigate } from "@solidjs/router";
import { createSignal, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  EmptyState,
  errorText,
  Page,
  Resource,
  StatusFlag,
  toast,
  type HeaderReadout,
} from "~/ui";
import { createSettled } from "~/lib/settled";
import type { PagePath } from "~/routes";
import { AccountDialog, type AccountTask } from "../components/AccountDialog";
import { ComposeDrawer } from "../components/ComposeDrawer";
import { Mailbox } from "../components/Mailbox";
import { newMessage, type ComposeStart } from "../compose";
import { finishSignIn, refreshMail, useEmailAccounts } from "../data";
import type { EmailAccount } from "../model";
import { takeSignInReturn } from "../signInReturn";

export function EmailInboxScreen(): JSX.Element {
  const accounts = useEmailAccounts();
  const settled = createSettled(accounts);
  const location = useLocation();
  const navigate = useNavigate();
  const [pickedAccountId, setPickedAccountId] = createSignal("");
  const [accountTask, setAccountTask] = createSignal<AccountTask | null>(null);
  const [signingIn, setSigningIn] = createSignal(false);
  const [compose, setCompose] = createSignal<ComposeStart | null>(null);
  const [sidebarOpen, setSidebarOpen] = createSignal(false);
  /** The open mailbox's readouts, while there is one. */
  const [mailbox, setMailbox] = createSignal<() => HeaderReadout[]>();

  /** The picked account while it exists, else the first. */
  const accountIn = (list: EmailAccount[]): string =>
    (list.find(({ id }) => id === pickedAccountId()) ?? list[0])?.id ?? "";
  const accountId = () => accountIn(settled.value() ?? []);

  onSettled(() => {
    void takeSignInReturn(location.search, {
      clear: () => {
        navigate("/email" satisfies PagePath, { replace: true });
      },
      finish: async (state, code) => {
        setSigningIn(true);
        try {
          return await finishSignIn(state, code);
        } finally {
          setSigningIn(false);
        }
      },
      connected: (account) => {
        setPickedAccountId(account.id);
        toast.success(`"${account.name}" connected`);
      },
      refused: (error) =>
        toast.error(
          error === "access_denied"
            ? "Couldn't connect the account: access was declined."
            : `Couldn't connect the account: the sign-in ended with "${error}".`,
        ),
      failed: (err) =>
        toast.error(`Couldn't connect the account: ${errorText(err)}`),
    });
  });

  // Nothing to compose from or browse until an account is known.
  const hasAccounts = () => !settled.failed() && accountId() !== "";

  return (
    <Page
      title="Email"
      readouts={mailbox()?.() ?? []}
      actions={
        <>
          <Show when={signingIn()}>
            <StatusFlag status="info" pulse>
              Connecting
            </StatusFlag>
          </Show>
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
        </>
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
            hint="Connect one to read and send its mail here, and to let Talos help with it."
            action={
              <Button
                variant="primary"
                leading="plus"
                disabled={signingIn()}
                onClick={() => setAccountTask({ act: "add" })}
              >
                Add account
              </Button>
            }
          />
        }
      >
        {(list) => (
          <Mailbox
            accounts={list}
            accountId={accountIn(list())}
            onAccountSelect={(account) => setPickedAccountId(account.id)}
            onAccountTask={setAccountTask}
            sidebarOpen={sidebarOpen()}
            onSidebarClose={() => setSidebarOpen(false)}
            onReply={setCompose}
            onReadouts={(read) => setMailbox(() => read)}
          />
        )}
      </Resource>

      <Show when={accountTask()} keyed>
        {(task) => (
          <AccountDialog task={task} onClose={() => setAccountTask(null)} />
        )}
      </Show>

      <Show when={compose()} keyed>
        {(start) => (
          <ComposeDrawer start={start} onClose={() => setCompose(null)} />
        )}
      </Show>
    </Page>
  );
}
