import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { api } from "~/lib/api";
import type {
  EmailAccount,
  EmailFolder,
  EmailMessage,
  EmailUrgency,
  ReplySuggestion,
} from "./model";

/* ── Backend DTOs → seam types ────────────────────────────────────────────── */

interface AccountOut {
  id: string;
  name: string;
  address: string;
  provider: string;
  authKind: string;
  enabled: boolean;
  status: string;
  errorDetail: string | null;
  lastSyncedAt: string | null;
}

interface FolderOut {
  id: string;
  accountId: string;
  name: string;
  role: string;
  count: number;
}

interface MessageOut {
  id: string;
  accountId: string;
  folderId: string;
  from: string;
  fromName: string;
  to: string[];
  subject: string;
  snippet: string;
  body: string;
  receivedAt: string;
  read: boolean;
  flagged: boolean;
  urgency: string;
  tags: string[];
  spam: boolean;
  summary: string;
  replyText: string;
  quotedText: string | null;
  signature: string | null;
}

interface SuggestionOut {
  id: string;
  label: string;
  body: string;
}

interface SendResult {
  messageId: string;
}

function toAccount(dto: AccountOut): EmailAccount {
  return {
    id: dto.id,
    name: dto.name,
    address: dto.address,
    provider: dto.provider,
  };
}

function toFolder(dto: FolderOut): EmailFolder {
  return {
    id: dto.id,
    accountId: dto.accountId,
    name: dto.name,
    role: dto.role,
    count: dto.count,
  };
}

/**
 * Urgency is a backend verdict; this only narrows the wire string to the union the
 * screen renders, falling back to `normal` for a value it doesn't know.
 */
function toUrgency(value: string): EmailUrgency {
  return value === "high" || value === "low" ? value : "normal";
}

function toMessage(dto: MessageOut): EmailMessage {
  return {
    id: dto.id,
    accountId: dto.accountId,
    folderId: dto.folderId,
    from: dto.from,
    fromName: dto.fromName,
    to: dto.to,
    subject: dto.subject,
    snippet: dto.snippet,
    // The sender's own prose when the backend could split it from the quoted thread
    // (EMAIL-4); the whole body otherwise.
    body: dto.replyText || dto.body,
    receivedAt: dto.receivedAt,
    read: dto.read,
    urgency: toUrgency(dto.urgency),
    tags: dto.tags,
    spam: dto.spam,
    summary: dto.summary,
  };
}

/* ── Accounts ─────────────────────────────────────────────────────────────── */

async function fetchAccounts(): Promise<EmailAccount[]> {
  const rows = await api.get<AccountOut[]>("/mail/accounts");
  return rows.map(toAccount);
}

const getAccounts = query(fetchAccounts, "mail-accounts");

export function useEmailAccounts(): Accessor<EmailAccount[]> {
  return createMemo(() => getAccounts());
}

/* ── Folders ──────────────────────────────────────────────────────────────── */

async function fetchFolders(accountId: string): Promise<EmailFolder[]> {
  if (!accountId) return [];
  const rows = await api.get<FolderOut[]>(
    `/mail/accounts/${accountId}/folders`,
  );
  return rows.map(toFolder);
}

const getFolders = query(fetchFolders, "mail-folders");

export function useEmailFolders(
  accountId: () => string,
): Accessor<EmailFolder[]> {
  return createMemo(() => getFolders(accountId()));
}

/* ── Messages ─────────────────────────────────────────────────────────────── */

async function fetchMessages(
  accountId: string,
  folderId: string,
): Promise<EmailMessage[]> {
  if (!accountId) return [];
  const params = new URLSearchParams({ account_id: accountId });
  if (folderId) params.set("folder", folderId);
  const rows = await api.get<MessageOut[]>(`/mail/messages?${params}`);
  return rows.map(toMessage);
}

const getMessages = query(fetchMessages, "mail-messages");

const getSpam = query(async (account: string): Promise<EmailMessage[]> => {
  if (!account) return [];
  const params = new URLSearchParams({
    account_id: account,
    include_spam: "true",
    limit: "200",
  });
  const rows = await api.get<MessageOut[]>(`/mail/messages?${params}`);
  return rows.filter((m) => m.spam).map(toMessage);
}, "mail-spam");

const getMessage = query(async (id: string | null) => {
  if (!id) return null;
  return toMessage(await api.get<MessageOut>(`/mail/messages/${id}`));
}, "mail-message");

/**
 * The listing for one account+folder. Bodies are absent here — the backend serves the
 * list from its inbox cache (EMAIL-5) and fetches a body only when one is opened.
 */
export function useEmailMessages(
  accountId: () => string,
  folderId: () => string,
): Accessor<EmailMessage[]> {
  return createMemo(() => getMessages(accountId(), folderId()));
}

/** Invalidate what a mutation can change, folder unread counts included. */
function refreshEmailMessages(): void {
  void revalidate([
    getFolders.key,
    getMessages.key,
    getSpam.key,
    getMessage.key,
  ]);
}

/** Invalidate every mail read, for a Retry. */
export function refreshMail(): void {
  refreshEmailMessages();
  void revalidate([getAccounts.key, getSuggestions.key]);
}

/** The account's recent messages flagged as spam, which the listing leaves out. */
export function useEmailSpam(
  accountId: () => string,
): Accessor<EmailMessage[]> {
  return createMemo(() => getSpam(accountId()));
}

/** One message with its body, fetched from the provider on first open, then cached. */
export function useEmailMessage(
  messageId: () => string | null,
): Accessor<EmailMessage | null> {
  return createMemo(() => getMessage(messageId()));
}

/* ── Reply suggestions (EMAIL-3) ──────────────────────────────────────────── */

const getSuggestions = query(
  async (id: string | null): Promise<ReplySuggestion[]> => {
    if (!id) return [];
    return api.get<SuggestionOut[]>(`/mail/messages/${id}/suggestions`);
  },
  "mail-suggestions",
);

/** Drafts in the operator's voice; an empty list means there are none to offer. */
export function useReplySuggestions(
  messageId: () => string | null,
): Accessor<ReplySuggestion[]> {
  return createMemo(() => getSuggestions(messageId()));
}

/* ── Mutations ────────────────────────────────────────────────────────────── */

export async function markMessage(
  id: string,
  patch: { read?: boolean; flagged?: boolean },
): Promise<void> {
  await api.patch(`/mail/messages/${id}`, patch);
  refreshEmailMessages();
}

export async function sendMessage(input: {
  accountId: string;
  to: string[];
  subject: string;
  body: string;
  cc?: string[];
}): Promise<string> {
  const result = await api.post<SendResult>("/mail/send", {
    account_id: input.accountId,
    to: input.to,
    subject: input.subject,
    body: input.body,
    cc: input.cc,
  });
  refreshEmailMessages();
  return result.messageId;
}

export async function replyToMessage(
  messageId: string,
  body: string,
  replyAll = false,
): Promise<string> {
  const result = await api.post<SendResult>(
    `/mail/messages/${messageId}/reply`,
    { body, reply_all: replyAll },
  );
  refreshEmailMessages();
  return result.messageId;
}
