import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { api } from "~/lib/api";
import type { ChannelLink, DiscordConfig, DiscordStatus } from "./model";
import { createSerialEdits } from "~/lib/serialEdits";

interface StatusDto {
  configured: boolean;
  connected: boolean;
  bot_user: string | null;
  error: string | null;
  allowed_users: string[];
  allowed_channels: string[];
  approvals_to_dm: boolean;
}

interface LinkDto {
  id: string;
  channel: string;
  address: string;
  conversation_id: string;
  created_at: string;
}

function toStatus(dto: StatusDto): DiscordStatus {
  return {
    configured: dto.configured,
    connected: dto.connected,
    botUser: dto.bot_user,
    error: dto.error,
    allowedUsers: dto.allowed_users,
    allowedChannels: dto.allowed_channels,
    approvalsToDm: dto.approvals_to_dm,
  };
}

async function fetchStatus(): Promise<DiscordStatus> {
  return toStatus(await api.get<StatusDto>("/discord/status"));
}

const getStatus = query(fetchStatus, "discord-status");

const getLinks = query(async (): Promise<ChannelLink[]> => {
  const rows = await api.get<LinkDto[]>("/channels/links");
  return rows
    .filter((row) => row.channel === "discord")
    .map((row) => ({
      id: row.id,
      address: row.address,
      conversationId: row.conversation_id,
      createdAt: row.created_at,
    }));
}, "discord-links");

export function useDiscordStatus(): Accessor<DiscordStatus> {
  return createMemo(() => getStatus());
}

/** Re-read the connection state, which changes on its own as the bot connects. */
export function refreshDiscordStatus(): void {
  void revalidate(getStatus.key);
}

/** Applies one change to the stored settings, which the backend only replaces whole. */
export const changeDiscordConfig = createSerialEdits<DiscordConfig>(
  fetchStatus,
  async (config) => {
    await api.put("/discord/config", {
      allowed_users: config.allowedUsers,
      allowed_channels: config.allowedChannels,
      approvals_to_dm: config.approvalsToDm,
    });
    refreshDiscordStatus();
  },
);

export function useDiscordLinks(): Accessor<ChannelLink[]> {
  return createMemo(() => getLinks());
}

export function refreshDiscordLinks(): void {
  void revalidate(getLinks.key);
}

export async function unlinkDiscordChat(id: string): Promise<void> {
  await api.del(`/channels/links/${id}`);
  refreshDiscordLinks();
}
