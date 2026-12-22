import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  Drawer,
  errorText,
  Input,
  Row,
  Select,
  SavingFields,
  Stack,
  Text,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { setMcpCredentials } from "../data";
import type { McpAuthCredentials, McpServer } from "../model";

/** The credentials an auth-required server is dialled with. They are write-only, so the
 *  fields start blank and saving replaces what is stored. Mounted only while open. */
export function McpAuthDrawer(props: {
  server: McpServer;
  onClose: () => void;
}): JSX.Element {
  const [method, setMethod] =
    createSignal<McpAuthCredentials["method"]>("api_key");
  const [token, setToken] = createSignal("");
  const [username, setUsername] = createSignal("");
  const [password, setPassword] = createSignal("");
  const saves = createFormSave();
  const [error, setError] = createSignal<string | null>(null);

  const basic = () => method() === "basic";
  const dirty = () => [token(), username(), password()].some((v) => v !== "");
  const complete = () =>
    basic()
      ? username().trim() !== "" && password().trim() !== ""
      : token().trim() !== "";

  const save = async () => {
    if (!complete()) return;
    const creds: McpAuthCredentials = basic()
      ? {
          method: method(),
          username: username().trim(),
          password: password().trim(),
        }
      : { method: method(), token: token().trim() };
    const { id, name } = props.server;
    const sent = saves.start();
    if (!sent) return;
    setError(null);
    try {
      await setMcpCredentials(id, creds);
      toast.success(`Saved the credentials for "${name}".`);
      if (sent.here()) props.onClose();
    } catch (err) {
      const reason = `Couldn't save the credentials for "${name}": ${errorText(err)}`;
      if (sent.here()) setError(reason);
      else toast.error(reason);
    } finally {
      sent.done();
    }
  };

  return (
    <Drawer
      open
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void save()}
      title="Configure auth"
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
            disabled={!complete() || saves.saving()}
            onClick={() => void save()}
          >
            {saves.saving() ? "Saving…" : "Save credentials"}
          </Button>
        </Row>
      }
    >
      <Stack gap={4}>
        <Text variant="caption" tone="dim">
          Credentials are stored encrypted and never read back, so saving
          replaces what is stored. Server:{" "}
          <span class="text-bright">{props.server.name}</span>
        </Text>

        <SavingFields saving={saves.saving()}>
          <Select
            label="Auth method"
            value={method()}
            onChange={(v) => setMethod(v as McpAuthCredentials["method"])}
            options={[
              { value: "api_key", label: "API key" },
              { value: "bearer", label: "Bearer token" },
              { value: "basic", label: "Basic (username and password)" },
            ]}
          />

          <Show
            when={basic()}
            fallback={
              <Input
                label={method() === "api_key" ? "API key" : "Token"}
                type="password"
                value={token()}
                onInput={(e) => setToken(e.currentTarget.value)}
                placeholder="Paste your key here"
              />
            }
          >
            <Input
              label="Username"
              value={username()}
              onInput={(e) => setUsername(e.currentTarget.value)}
              placeholder="e.g. admin"
            />
            <Input
              label="Password"
              type="password"
              value={password()}
              onInput={(e) => setPassword(e.currentTarget.value)}
              placeholder="••••••••"
            />
          </Show>
        </SavingFields>

        <Show when={error()}>
          <Text variant="caption" tone="alert">
            {error()}
          </Text>
        </Show>
      </Stack>
    </Drawer>
  );
}
