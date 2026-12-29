import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { api, isApiError } from "~/lib/api";
import type {
  AccountInput,
  EmailAccount,
  EmailFolder,
  EmailLabel,
  EmailLabels,
  EmailMessage,
  EmailUrgency,
  LabelChange,
  OAuthClient,
  ReplySuggestion,
  SignInService,
} from "./model";

/* ── Backend DTOs → seam types ────────────────────────────────────────────── */

interface AccountOut {
  id: string;
  name: string;
  address: string;
  provider: string;
  authKind: string;
  config: Record<string, unknown>;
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

interface LabelListOut {
  labels: EmailLabel[];
  supported: boolean;
  blocked: string | null;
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
  labels: EmailLabel[];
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
    signsIn: dto.authKind === "oauth",
    config: dto.config,
    enabled: dto.enabled,
    failure:
      dto.status === "error" ? (dto.errorDetail ?? "it didn't answer") : null,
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
    labels: dto.labels,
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

export async function createAccount(
  provider: string,
  input: AccountInput,
): Promise<EmailAccount> {
  const made = await api.post<AccountOut>("/mail/accounts", {
    provider,
    ...input,
  });
  refreshMail();
  return toAccount(made);
}

export async function updateAccount(
  id: string,
  patch: Partial<AccountInput> & { enabled?: boolean },
): Promise<EmailAccount> {
  const changed = await api.patch<AccountOut>(`/mail/accounts/${id}`, patch);
  refreshMail();
  return toAccount(changed);
}

/** Connects to the account's servers. A refusal is in the answer's `failure`, not thrown. */
export async function testAccount(id: string): Promise<EmailAccount> {
  const tested = await api.post<AccountOut>(`/mail/accounts/${id}/probe`);
  refreshMail();
  return toAccount(tested);
}

export async function removeAccount(id: string): Promise<void> {
  await api.del(`/mail/accounts/${id}`);
  // Only the list: the open mailbox's reads would fail on the account just removed.
  void revalidate(getAccounts.key);
}

/* ── Google and Microsoft sign-in ─────────────────────────────────────────── */

const getOAuthClients = query(
  () => api.get<OAuthClient[]>("/mail/oauth/clients"),
  "mail-oauth-clients",
);

export function useOAuthClients(): Accessor<OAuthClient[]> {
  return createMemo(() => getOAuthClients());
}

export function refreshOAuthClients(): void {
  void revalidate(getOAuthClients.key);
}

/** Saves this install's OAuth client. Without a secret, the stored one stays. */
export async function saveOAuthClient(
  service: SignInService,
  clientId: string,
  clientSecret: string,
): Promise<void> {
  await api.put(`/mail/oauth/clients/${service}`, {
    client_id: clientId,
    client_secret: clientSecret || null,
  });
  refreshOAuthClients();
}

/** Begins a sign-in and returns the consent page's address. With an account, the
 *  sign-in reconnects it. */
export async function startSignIn(
  service: SignInService,
  origin: string,
  target: { name: string } | { accountId: string },
): Promise<string> {
  const started = await api.post<{ url: string }>("/mail/oauth/start", {
    service,
    origin,
    ...("accountId" in target
      ? { account_id: target.accountId }
      : { name: target.name }),
  });
  return started.url;
}

export async function finishSignIn(
  state: string,
  code: string,
): Promise<EmailAccount> {
  const account = await api.post<AccountOut>("/mail/oauth/finish", {
    state,
    code,
  });
  refreshMail();
  return toAccount(account);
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

/* ── Labels ───────────────────────────────────────────────────────────────── */

const labelsPath = (accountId: string): string =>
  `/mail/accounts/${accountId}/labels`;

/** An id can be a name with a slash in it, so it goes in the query. */
const labelPath = (accountId: string, labelId: string): string =>
  `${labelsPath(accountId)}?${new URLSearchParams({ label_id: labelId })}`;

const getLabels = query(async (accountId: string): Promise<EmailLabels> => {
  if (!accountId) return { labels: [], supported: false, blocked: false };
  const { labels, supported, blocked } = await api.get<LabelListOut>(
    labelsPath(accountId),
  );
  return { labels, supported, blocked: blocked !== null };
}, "mail-labels");

export function useEmailLabels(accountId: () => string): Accessor<EmailLabels> {
  return createMemo(() => getLabels(accountId()));
}

export async function createLabel(
  accountId: string,
  name: string,
): Promise<EmailLabel> {
  const made = await api.post<EmailLabel>(labelsPath(accountId), { name });
  refreshFolders();
  return made;
}

/** The renamed label, whose id can have changed with its name. */
export async function renameLabel(
  accountId: string,
  labelId: string,
  name: string,
): Promise<EmailLabel> {
  const path = labelPath(accountId, labelId);
  const renamed = await api.patch<EmailLabel>(path, { name });
  refreshMail();
  return renamed;
}

export async function deleteLabel(
  accountId: string,
  labelId: string,
): Promise<void> {
  await api.del(labelPath(accountId, labelId));
  refreshMail();
}

export async function changeLabels(
  messageId: string,
  change: LabelChange,
): Promise<void> {
  await api.patch(`/mail/messages/${messageId}/labels`, change);
  pollMessages();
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
  try {
    return toMessage(await api.get<MessageOut>(`/mail/messages/${id}`));
  } catch (err) {
    // It left the folder, here or in another mail app.
    if (isApiError(err) && err.status === 404) return null;
    throw err;
  }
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
  void revalidate([getAccounts.key, getLabels.key, getSuggestions.key]);
}

/** Picks up what the backend has synced meanwhile. The folders and labels are left out, since
 *  each read of those goes to the mail server; `refreshFolders` has them. */
export function pollMessages(): void {
  void revalidate([getMessages.key, getSpam.key, getMessage.key]);
}

export function refreshFolders(): void {
  void revalidate([getFolders.key, getLabels.key]);
}

/** Checks a folder against the mail server now, for changes made elsewhere, which otherwise
 *  happens in the background. The inbox when `folderId` is empty. */
export async function syncFolder(
  accountId: string,
  folderId: string,
): Promise<void> {
  const params = new URLSearchParams({
    account_id: accountId,
    refresh: "true",
    limit: "1",
  });
  if (folderId) params.set("folder", folderId);
  await api.get<MessageOut[]>(`/mail/messages?${params}`);
  refreshMail();
}

/** The account's recent messages flagged as spam, which the listing leaves out. */
export function useEmailSpam(
  accountId: () => string,
): Accessor<EmailMessage[]> {
  return createMemo(() => getSpam(accountId()));
}

/** One message with its body, fetched from the provider on first open, then cached. Null once
 *  it has left the folder it was listed in. */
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
