import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { usePoll } from "~/lib/usePoll";
import {
  Button,
  Resource,
  SettingList,
  SettingRow,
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
            <SettingList label="Connection">
              <SettingRow
                label="Bot"
                description="The bot token is a service key, set in Settings → Service keys."
                below={
                  <Show when={!current().connected && current().error}>
                    {(error) => (
                      <Text
                        variant="caption"
                        tone="alert"
                        as="p"
                        class="mt-2 break-words"
                      >
                        {error()}
                      </Text>
                    )}
                  </Show>
                }
              >
                {connectionFlag(current())}
                <Button
                  size="sm"
                  onClick={() => props.openSection("service-keys")}
                >
                  Set token
                </Button>
              </SettingRow>
            </SettingList>

            <SettingList label="Who can talk to Talos">
              <IdListField
                label="Users"
                description="Discord user ids allowed to message the bot, and to approve from its buttons. Everyone else is ignored."
                ids={current().allowedUsers}
                onAdd={(id) => addId("allowedUsers", id)}
                onRemove={(id) => void removeId("allowedUsers", id)}
              />
              <IdListField
                label="Channels"
                description="Server channel ids the bot answers in. Direct messages need no entry."
                ids={current().allowedChannels}
                onAdd={(id) => addId("allowedChannels", id)}
                onRemove={(id) => void removeId("allowedChannels", id)}
              />
              <SettingRow
                label="Send other approvals to my DMs"
                description="Approval requests from threads not started on Discord arrive as a direct message. Needs exactly one allowed user."
              >
                <Toggle
                  aria-label="Send other approvals to my DMs"
                  checked={current().approvalsToDm}
                  onChange={(approvalsToDm) =>
                    void save((config) => ({ ...config, approvalsToDm }))
                  }
                />
              </SettingRow>
            </SettingList>
          </>
        )}
      </Resource>

      <SettingList label="Linked channels">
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
                <SettingRow label={link.address}>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void unlink(link)}
                  >
                    Unlink
                  </Button>
                </SettingRow>
              )}
            </For>
          )}
        </Resource>
      </SettingList>
    </Stack>
  );
}
