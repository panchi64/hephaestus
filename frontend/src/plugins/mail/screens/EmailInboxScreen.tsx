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
import { AccountPicker } from "../components/AccountPicker";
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
  const [foldersOpen, setFoldersOpen] = createSignal(false);
  /** The open mailbox's readouts, while there is one. */
  const [mailbox, setMailbox] = createSignal<() => HeaderReadout[]>();

  /** The picked account while it exists, else the first. */
  const pickedIn = (list: EmailAccount[]): EmailAccount | undefined =>
    list.find(({ id }) => id === pickedAccountId()) ?? list[0];
  /** What the header acts on: nothing until an account is known. */
  const account = () =>
    settled.failed() ? undefined : pickedIn(settled.value() ?? []);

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
      connected: ({ id, name }) => {
        setPickedAccountId(id);
        toast.success(`"${name}" connected`);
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
          <Show when={account()}>
            {(selected) => (
              <>
                <Button
                  variant="ghost"
                  leading="folder"
                  class="lg:hidden"
                  aria-label="Folders"
                  onClick={() => setFoldersOpen(true)}
                >
                  <span class="max-md:hidden">Folders</span>
                </Button>
                <AccountPicker
                  accounts={settled.value() ?? []}
                  selected={selected()}
                  onSelect={({ id }) => setPickedAccountId(id)}
                  onTask={setAccountTask}
                />
                <Button
                  variant="primary"
                  leading="plus"
                  aria-label="Compose"
                  onClick={() => setCompose(newMessage(selected().id))}
                >
                  <span class="max-md:hidden">Compose</span>
                </Button>
              </>
            )}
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
          <Show when={pickedIn(list())?.id} keyed>
            {(id) => (
              <Mailbox
                accountId={id}
                foldersOpen={foldersOpen()}
                onFoldersClose={() => setFoldersOpen(false)}
                onReply={setCompose}
                onReadouts={(read) => setMailbox(() => read)}
              />
            )}
          </Show>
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
