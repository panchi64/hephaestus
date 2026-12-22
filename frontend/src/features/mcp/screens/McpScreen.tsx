import { createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  countStatus,
  DirectoryScreen,
  errorText,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { createInFlight } from "~/lib/inFlight";
import { createSettled } from "~/lib/settled";
import {
  connectMcpServer,
  deleteMcpServer,
  refreshMcpServers,
  setMcpToolPolicy,
  useMcpServers,
} from "../data";
import { McpAuthDrawer } from "../components/McpAuthDrawer";
import { McpServerCard } from "../components/McpServerCard";
import { RegisterServerDialog } from "../components/RegisterServerDialog";
import type { McpServer } from "../model";

/** Above this many servers the list earns a search field. */
const TOOLBAR_THRESHOLD = 5;

/** The external tool servers Talos can reach, and per tool whether it is offered and
 *  whether it may run without asking. */
export function McpScreen(): JSX.Element {
  const servers = useMcpServers();
  const settledServers = createSettled(servers);
  // The directory lists ids, so a refetch keeps each card and what is open in it.
  const serverIds = createMemo(() => servers().map((s) => s.id));
  const byId = (id: string): McpServer | undefined =>
    servers().find((s) => s.id === id);
  const nameOf = (id: string): string => byId(id)?.name ?? "";
  const [registerOpen, setRegisterOpen] = createSignal(false);
  const connecting = createInFlight();
  const [authTarget, setAuthTarget] = createSignal<McpServer | null>(null);

  async function setToolPolicy(
    serverId: string,
    toolName: string,
    patch: { enabled?: boolean; trusted?: boolean },
  ) {
    try {
      await setMcpToolPolicy(serverId, toolName, patch);
    } catch (err) {
      toast.error(`Couldn't update "${toolName}": ${errorText(err)}`);
    }
  }

  async function retryConnection(server: McpServer) {
    await connecting.run(server.id, async () => {
      try {
        // A refused connection is a 200 carrying the reason, not a thrown error.
        const updated = await connectMcpServer(server.id);
        if (updated.status === "connected") {
          toast.success(
            `"${updated.name}" connected — ${updated.tools.length} tools discovered.`,
          );
        } else {
          toast.error(
            `Couldn't connect to "${updated.name}": ${updated.errorMessage ?? "it didn't answer"}`,
          );
        }
      } catch (err) {
        toast.error(`Couldn't connect to "${server.name}": ${errorText(err)}`);
      }
    });
  }

  const connectedCount = (list: McpServer[]) =>
    list.filter((s) => s.status === "connected").length;

  const registerButton = (variant: "default" | "primary") => (
    <Button
      variant={variant}
      leading="plus"
      onClick={() => setRegisterOpen(true)}
    >
      Register server
    </Button>
  );

  return (
    <DirectoryScreen
      header={
        <SettingsPageHeader
          section="mcp"
          status={
            <Show when={!settledServers.failed() && settledServers.value()}>
              {(list) => (
                <StatusFlag
                  status={countStatus(connectedCount(list()))}
                  dot
                >{`${connectedCount(list())} connected`}</StatusFlag>
              )}
            </Show>
          }
          actions={registerButton("default")}
        />
      }
      items={serverIds}
      onRetry={refreshMcpServers}
      loadingLabel="Loading servers"
      framed={false}
      toolbarThreshold={TOOLBAR_THRESHOLD}
      intro={
        <Text variant="caption" tone="dim">
          MCP servers expose tools Talos can call. Every one of them asks for
          your approval before it runs until you trust it — one tool at a time,
          never a whole server.
        </Text>
      }
      searchPlaceholder="Search servers…"
      search={nameOf}
      sorts={{
        name: {
          label: "Name",
          compare: (a, b) => nameOf(a).localeCompare(nameOf(b)),
        },
        status: {
          label: "Status",
          compare: (a, b) =>
            (byId(a)?.status ?? "").localeCompare(byId(b)?.status ?? ""),
        },
      }}
      initialSort="name"
      empty={{
        icon: "plug",
        message: "No servers",
        hint: "Model Context Protocol (MCP) lets Talos call external tools — file access, search, custom APIs — exposed by a server. Register one to get started.",
        action: registerButton("default"),
      }}
      noMatch={{
        icon: "search",
        message: "No matches",
        hint: "No servers match your search.",
      }}
      remove={{
        confirm: (id) => ({
          title: `Delete server "${nameOf(id)}"?`,
          detail:
            "Talos loses access to its tools, and its stored credentials are deleted. This can't be undone.",
          confirmLabel: "Delete",
          tone: "alert",
        }),
        run: (id) => deleteMcpServer(id),
        success: (id) => `Deleted "${nameOf(id)}"`,
        failure: (err, id) =>
          `Couldn't delete "${nameOf(id)}": ${errorText(err)}`,
      }}
      dialogs={
        <>
          <Show when={registerOpen()}>
            <RegisterServerDialog onClose={() => setRegisterOpen(false)} />
          </Show>
          <Show when={authTarget()}>
            {(server) => (
              <McpAuthDrawer
                server={server()}
                onClose={() => setAuthTarget(null)}
              />
            )}
          </Show>
        </>
      }
    >
      {(id, actions) => {
        // A deleted server's card holds its last reading until the row goes.
        const server = createMemo<McpServer>((last) => byId(id) ?? last!);
        return (
          <McpServerCard
            server={server()}
            busy={connecting.has(id)}
            onSetToolPolicy={setToolPolicy}
            onRetry={(s) => void retryConnection(s)}
            onConfigureAuth={(s) => setAuthTarget(s)}
            onDelete={(s) => actions.remove(s.id)}
          />
        );
      }}
    </DirectoryScreen>
  );
}
