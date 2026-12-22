import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  errorText,
  Icon,
  InfoHint,
  Input,
  Panel,
  Row,
  Stack,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { configureVault, unlockVault } from "../data";

/** Rough passphrase-strength label for the setup field. The backend never sees it. */
function passphraseStrength(
  pw: string,
): { label: string; status: "alert" | "warn" | "nominal" } | null {
  if (!pw) return null;
  let score = 0;
  if (pw.length >= 8) score++;
  if (pw.length >= 12) score++;
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) score++;
  if (/\d/.test(pw)) score++;
  if (/[^A-Za-z0-9]/.test(pw)) score++;
  if (score <= 2) return { label: "Weak", status: "alert" };
  if (score <= 3) return { label: "Fair", status: "warn" };
  return { label: "Strong", status: "nominal" };
}

/** Create the vault's passphrase, or enter it to unlock. */
export function VaultGate(props: { configured: boolean }): JSX.Element {
  const [passphrase, setPassphrase] = createSignal("");
  const [error, setError] = createSignal<string | null>(null);
  const [busy, setBusy] = createSignal(false);

  const submit = async () => {
    const pw = passphrase();
    if (!pw || busy()) return;
    const creating = !props.configured;
    setBusy(true);
    try {
      if (creating) await configureVault(pw);
      else await unlockVault(pw);
      toast.success(creating ? "Vault created" : "Vault unlocked");
      setPassphrase("");
    } catch (err) {
      const what = creating
        ? "Couldn't create the vault"
        : "Couldn't unlock the vault";
      setError(`${what}: ${errorText(err)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel
      label={props.configured ? "Vault locked" : "Vault not set up"}
      state={props.configured ? "alert" : "default"}
    >
      <Stack gap={4}>
        <Row gap={3} align="center">
          <Icon name="lock" size={24} class="shrink-0 text-dim" />
          <Stack gap={1} class="min-w-0">
            <Row gap={2} align="center">
              <Text variant="readout" tone="bright">
                {props.configured
                  ? "Vault passphrase required"
                  : "Choose a vault passphrase"}
              </Text>
              <InfoHint label="Credentials are sealed with a key derived from this passphrase, which is never stored and never leaves memory. It is separate from your login password: unlocking the app does not unlock the vault, and restarting re-locks it." />
            </Row>
            <Text variant="caption" tone="dim">
              {props.configured
                ? "Enter the vault passphrase to access stored credentials."
                : "No vault exists yet. The passphrase you choose here can't be recovered."}
            </Text>
          </Stack>
        </Row>
        <Input
          label={props.configured ? "Vault passphrase" : "New vault passphrase"}
          type="password"
          value={passphrase()}
          onInput={(e) => {
            setPassphrase(e.currentTarget.value);
            setError(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") void submit();
          }}
          invalid={error() !== null}
          hint={error() ?? undefined}
          placeholder="••••••••"
        />
        <Show when={!props.configured && passphraseStrength(passphrase())}>
          {(s) => (
            <Row gap={2} align="center" class="flex-wrap">
              <Text variant="micro" tone="dim">
                Strength
              </Text>
              <StatusFlag status={s().status} dot>
                {s().label}
              </StatusFlag>
              <Text variant="caption" tone="dim">
                Use 12+ characters mixing case, digits, and symbols.
              </Text>
            </Row>
          )}
        </Show>
        <Button
          variant="primary"
          leading="key"
          disabled={busy() || !passphrase()}
          onClick={() => void submit()}
        >
          {props.configured ? "Unlock vault" : "Create vault"}
        </Button>
        <Text variant="caption" tone="dim">
          Talos asks for your approval every time it reads a credential.
        </Text>
      </Stack>
    </Panel>
  );
}
