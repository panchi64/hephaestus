import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  errorText,
  Input,
  Modal,
  Resource,
  Row,
  SavingFields,
  Select,
  Stack,
  Text,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { createSettled } from "~/lib/settled";
import type { PagePath } from "~/routes";
import {
  ACCOUNT_KINDS,
  accountService,
  SERVICE_LABEL,
  type AccountKind,
} from "../accountForm";
import {
  refreshOAuthClients,
  saveOAuthClient,
  startSignIn,
  useEmailAccounts,
  useOAuthClients,
} from "../data";
import type { EmailAccount, SignInService } from "../model";
import { OAuthClientFields } from "./OAuthClientFields";

const RETURN_PAGE = "/email" satisfies PagePath;

/** Sends the operator to Google or Microsoft to add an account, or to reconnect one.
 *  Mounted only while open. */
export function SignInDialog(props: {
  /** The account to reconnect; a new one without it. */
  account?: EmailAccount;
  service: SignInService;
  /** Picked a type while adding. */
  onKind: (kind: AccountKind) => void;
  onClose: () => void;
}): JSX.Element {
  const clients = useOAuthClients();
  const settled = createSettled(clients);
  const accounts = createSettled(useEmailAccounts());
  const [name, setName] = createSignal("");
  /** What was typed over the saved client ID; undefined until something is. */
  const [typedId, setTypedId] = createSignal<string>();
  const [secret, setSecret] = createSignal("");
  const [changing, setChanging] = createSignal(false);
  const [failure, setFailure] = createSignal("");
  const saves = createFormSave();

  const origin = window.location.origin;
  const client = () =>
    settled.value()?.find(({ service }) => service === props.service);
  const ready = () => {
    const saved = client();
    return saved !== undefined && saved.clientId !== "" && saved.hasSecret;
  };
  const settingUp = () => changing() || !ready();
  const clientId = () => typedId() ?? client()?.clientId ?? "";
  /** Other accounts signed in through the client that is about to be replaced. */
  const cutOff = () => {
    const saved = client()?.clientId ?? "";
    if (!saved || clientId().trim() === saved) return [];
    return (accounts.value() ?? []).filter(
      (each) =>
        accountService(each) === props.service && each.id !== props.account?.id,
    );
  };
  const dirty = () =>
    name() !== "" || typedId() !== undefined || secret() !== "";
  const canContinue = () =>
    client() !== undefined &&
    (!settingUp() ||
      (clientId().trim() !== "" &&
        (secret().trim() !== "" || client()?.hasSecret === true)));

  const pickKind = (value: string): void => {
    setTypedId(undefined);
    setSecret("");
    setChanging(false);
    setFailure("");
    props.onKind(value as AccountKind);
  };

  const submit = async (): Promise<void> => {
    if (!canContinue()) return;
    const { service, account } = props;
    const newClient = settingUp()
      ? { id: clientId().trim(), secret: secret().trim() }
      : null;
    const target = account
      ? { accountId: account.id }
      : { name: name().trim() };
    const sent = saves.start();
    if (!sent) return;
    setFailure("");
    try {
      if (newClient) {
        await saveOAuthClient(service, newClient.id, newClient.secret);
      }
      const url = await startSignIn(service, origin, target);
      // A cancelled dialog must not take the page away.
      if (sent.here()) window.location.assign(url);
    } catch (err) {
      if (sent.here()) setFailure(`Couldn't start: ${errorText(err)}`);
    } finally {
      sent.done();
    }
  };

  return (
    <Modal
      open
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void submit()}
      title={props.account ? "Reconnect account" : "Add account"}
      footer={
        <Row gap={2}>
          <Button
            variant="ghost"
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            pending={saves.saving()}
            pendingLabel="Opening"
            disabled={!canContinue()}
            onClick={() => void submit()}
          >
            {`Continue to ${SERVICE_LABEL[props.service]}`}
          </Button>
        </Row>
      }
    >
      <Stack gap={4}>
        <SavingFields saving={saves.saving()}>
          <Show
            when={props.account}
            fallback={
              <>
                <Select
                  label="Account type"
                  value={props.service}
                  options={ACCOUNT_KINDS}
                  onChange={pickKind}
                />
                <Input
                  label="Account name"
                  placeholder="e.g. Personal"
                  hint="Leave it blank to use the email address."
                  value={name()}
                  onInput={(e) => setName(e.currentTarget.value)}
                />
              </>
            }
          >
            {(account) => (
              <Text variant="caption" tone="dim" as="p">
                {`Sign in as ${account().address} to reconnect "${account().name}".`}
              </Text>
            )}
          </Show>
          <Resource
            data={clients}
            errorMessage="Couldn't load the sign-in setup"
            onRetry={refreshOAuthClients}
          >
            {() => (
              <Show when={client()}>
                {(current) => (
                  <Show
                    when={settingUp()}
                    fallback={
                      <Row gap={2} justify="between">
                        <Text variant="caption" tone="dim">
                          {`This install is registered with ${SERVICE_LABEL[props.service]}.`}
                        </Text>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setChanging(true)}
                        >
                          Change client
                        </Button>
                      </Row>
                    }
                  >
                    <OAuthClientFields
                      client={current()}
                      redirectUri={`${origin}${RETURN_PAGE}`}
                      clientId={clientId()}
                      clientSecret={secret()}
                      onClientId={setTypedId}
                      onClientSecret={setSecret}
                    />
                    <Show when={cutOff().length > 0}>
                      <Text variant="caption" tone="warn" as="p">
                        {`Continuing replaces the client these accounts use, and each will need Reconnect: ${cutOff()
                          .map((each) => each.name)
                          .join(", ")}.`}
                      </Text>
                    </Show>
                  </Show>
                )}
              </Show>
            )}
          </Resource>
        </SavingFields>
        <Show when={failure()}>
          <Text variant="caption" tone="alert" as="p" class="break-words">
            {failure()}
          </Text>
        </Show>
      </Stack>
    </Modal>
  );
}
