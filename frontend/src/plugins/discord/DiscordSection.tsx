import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { usePoll } from "~/lib/usePoll";
import {
  Button,
  Panel,
  Resource,
  Row,
  Stack,
  StatusFlag,
  Text,
  Toggle,
  confirmThen,
  errorText,
  toast,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import {
  changeDiscordConfig,
  refreshDiscordLinks,
  refreshDiscordStatus,
  unlinkDiscordChat,
  useDiscordLinks,
  useDiscordStatus,
} from "./data";
import { IdListField } from "./IdListField";
import type { ChannelLink, DiscordConfig, DiscordStatus } from "./model";
import type { PluginSettingsProps } from "../types";

const STATUS_POLL_MS = 5_000;

type IdList = "allowedUsers" | "allowedChannels";

function connectionFlag(status: DiscordStatus): JSX.Element {
  if (status.connected)
    return (
      <StatusFlag status="nominal">
        {status.botUser ? `Connected · ${status.botUser}` : "Connected"}
      </StatusFlag>
    );
  if (status.error)
    return <StatusFlag status="alert">Not connected</StatusFlag>;
  if (!status.configured)
    return <StatusFlag status="idle">No bot token</StatusFlag>;
  return <StatusFlag status="warn">Connecting</StatusFlag>;
}

export function DiscordSection(props: PluginSettingsProps): JSX.Element {
  const status = useDiscordStatus();
  const links = useDiscordLinks();
  usePoll(refreshDiscordStatus, STATUS_POLL_MS, { visibleOnly: true });

  const save = async (
    edit: (config: DiscordConfig) => DiscordConfig,
  ): Promise<boolean> => {
    try {
      await changeDiscordConfig(edit);
      return true;
    } catch (err) {
      toast.error(`Couldn't save the Discord settings. ${errorText(err)}`);
      return false;
    }
  };

  const addId = (list: IdList, id: string): Promise<boolean> =>
    save((config) =>
      config[list].includes(id)
        ? config
        : { ...config, [list]: [...config[list], id] },
    );

  const removeId = async (list: IdList, id: string): Promise<void> => {
    const removed = await save((config) => ({
      ...config,
      [list]: config[list].filter((x) => x !== id),
    }));
    if (!removed) return;
    toast.info(`Removed ${id}.`, {
      action: {
        label: "Undo",
        onClick: () => void addId(list, id),
        outlivesLock: true,
      },
    });
  };

  const unlink = (link: ChannelLink) =>
    confirmThen({
      title: `Unlink ${link.address}?`,
      detail:
        "The thread stays. The next message from this address starts a new one.",
      confirmLabel: "Unlink",
      tone: "alert",
      run: () => unlinkDiscordChat(link.id),
      failure: (err) => `Couldn't unlink ${link.address}. ${errorText(err)}`,
    });

  return (
    <Stack gap={6}>
      <SettingsPageHeader section="discord" />

      <Resource data={status} onRetry={refreshDiscordStatus}>
        {(current) => (
          <>
            <Panel label="Connection">
              <Stack gap={2}>
                <Row align="center" justify="between" gap={3} class="flex-wrap">
                  <Stack gap={1}>
                    <Text variant="label" tone="default">
                      Bot
                    </Text>
                    <Text variant="caption" tone="dim">
                      The bot token is a service key; set it in Settings →
                      Service keys.
                    </Text>
                  </Stack>
                  <Row gap={2} align="center">
                    {connectionFlag(current())}
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => props.openSection("service-keys")}
                    >
                      Set token
                    </Button>
                  </Row>
                </Row>
                <Show when={!current().connected && current().error}>
                  {(error) => (
                    <Text variant="caption" tone="alert" class="break-words">
                      {error()}
                    </Text>
                  )}
                </Show>
              </Stack>
            </Panel>

            <Panel label="Who can talk to Talos">
              <Stack gap={4}>
                <IdListField
                  label="Users"
                  hint="Discord user ids allowed to message the bot, and to approve from its buttons. Everyone else is ignored."
                  ids={current().allowedUsers}
                  onAdd={(id) => addId("allowedUsers", id)}
                  onRemove={(id) => void removeId("allowedUsers", id)}
                />
                <IdListField
                  label="Channels"
                  hint="Server channel ids the bot answers in. Direct messages need no entry."
                  ids={current().allowedChannels}
                  onAdd={(id) => addId("allowedChannels", id)}
                  onRemove={(id) => void removeId("allowedChannels", id)}
                />
                <Row align="center" justify="between" gap={3}>
                  <Stack gap={1}>
                    <Text variant="label" tone="default">
                      Send other approvals to my DMs
                    </Text>
                    <Text variant="caption" tone="dim">
                      Approval requests from threads not started on Discord
                      arrive as a direct message. Needs exactly one allowed
                      user.
                    </Text>
                  </Stack>
                  <Toggle
                    aria-label="Send other approvals to my DMs"
                    checked={current().approvalsToDm}
                    onChange={(approvalsToDm) =>
                      void save((config) => ({ ...config, approvalsToDm }))
                    }
                  />
                </Row>
              </Stack>
            </Panel>
          </>
        )}
      </Resource>

      <Panel label="Linked channels" flush>
        <Resource
          data={links}
          onRetry={refreshDiscordLinks}
          isEmpty={(rows) => rows.length === 0}
          empty={
            <div class="p-3">
              <Text variant="caption" tone="dim">
                No channels are linked yet. Message the bot to start one.
              </Text>
            </div>
          }
        >
          {(rows) => (
            <For each={rows()}>
              {(link) => (
                <Row align="center" justify="between" gap={3} class="px-3 py-2">
                  <Text variant="label" tone="bright" class="min-w-0 break-all">
                    {link.address}
                  </Text>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void unlink(link)}
                  >
                    Unlink
                  </Button>
                </Row>
              )}
            </For>
          )}
        </Resource>
      </Panel>
    </Stack>
  );
}
