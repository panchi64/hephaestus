import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  errorText,
  Input,
  Modal,
  Row,
  Select,
  SavingFields,
  Stack,
  Text,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { registerMcpServer } from "../data";
import type { McpTransport } from "../model";

/** Register a server and connect to it in one step. A server that refuses is still
 *  registered, and the toast says why it didn't connect. Mounted only while open. */
export function RegisterServerDialog(props: {
  onClose: () => void;
}): JSX.Element {
  const [name, setName] = createSignal("");
  const [transport, setTransport] = createSignal<McpTransport>("stdio");
  const [url, setUrl] = createSignal("");
  const [command, setCommand] = createSignal("");
  const saves = createFormSave();

  /** The command line is typed as one string; the backend stores command and args. */
  const commandParts = (): { command: string; args: string[] } => {
    const [head = "", ...args] = command().trim().split(/\s+/);
    return { command: head, args };
  };

  const dirty = () => [name(), url(), command()].some((v) => v !== "");
  const canRegister = () =>
    name().trim() !== "" &&
    (transport() === "stdio" ? command().trim() : url().trim()) !== "" &&
    !saves.saving();

  const submit = async () => {
    if (!canRegister()) return;
    const label = name().trim();
    const stdio = transport() === "stdio";
    const sent = saves.start();
    if (!sent) return;
    try {
      const created = await registerMcpServer({
        name: label,
        transport: transport(),
        ...(stdio ? commandParts() : { url: url().trim() }),
      });
      if (sent.here()) props.onClose();
      if (created.status === "connected") {
        toast.success(
          `"${label}" registered — ${created.tools.length} tools discovered.`,
        );
      } else {
        toast.error(
          `Couldn't connect to "${label}": ${created.errorMessage ?? "it didn't answer"}. It is registered; use Retry once it is running.`,
        );
      }
    } catch (err) {
      toast.error(`Couldn't register "${label}": ${errorText(err)}`);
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
      title="Register MCP server"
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
            onClick={() => void submit()}
            disabled={!canRegister()}
          >
            {saves.saving() ? "Connecting…" : "Register"}
          </Button>
        </Row>
      }
    >
      <Stack gap={4}>
        <SavingFields saving={saves.saving()}>
          <Input
            label="Server name"
            value={name()}
            onInput={(e) => setName(e.currentTarget.value)}
            placeholder="e.g. My Custom MCP"
          />
          <Select
            label="Transport"
            value={transport()}
            onChange={(v) => setTransport(v as McpTransport)}
            options={[
              { value: "stdio", label: "Stdio (local subprocess)" },
              { value: "http", label: "HTTP (streamable)" },
              { value: "sse", label: "SSE" },
            ]}
          />
          <Show
            when={transport() === "stdio"}
            fallback={
              <Input
                label="URL"
                value={url()}
                onInput={(e) => setUrl(e.currentTarget.value)}
                placeholder="e.g. http://localhost:8080/mcp"
              />
            }
          >
            <Input
              label="Command"
              value={command()}
              onInput={(e) => setCommand(e.currentTarget.value)}
              placeholder="e.g. npx -y @modelcontextprotocol/server-name"
            />
          </Show>
        </SavingFields>
        <Text variant="caption" tone="dim">
          Registering connects to the server and discovers its tools. Each tool
          arrives switched on but untrusted, so it asks before it runs. For a
          server that needs sign-in, use Configure auth on its card.
        </Text>
      </Stack>
    </Modal>
  );
}
