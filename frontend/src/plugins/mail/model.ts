/** Email feature data contracts. */

export type EmailUrgency = "low" | "normal" | "high";

export interface EmailAccount {
  id: string;
  name: string;
  address: string;
  provider: string;
  /** Signs in with Google or Microsoft rather than a stored password. */
  signsIn: boolean;
  /** Connection settings by backend key, such as `imap_host`. */
  config: Record<string, unknown>;
  /** Off while paused: nothing syncs it, and Talos leaves it alone. */
  enabled: boolean;
  /** Why the last connection failed; null while it works or is untried. */
  failure: string | null;
}

/** What a password account is saved with. A missing password keeps the stored one. */
export interface AccountInput {
  name: string;
  address: string;
  config: Record<string, unknown>;
  password?: string;
}

export type SignInService = "google" | "microsoft";

/** This install's registration with Google or Microsoft. */
export interface OAuthClient {
  service: SignInService;
  clientId: string;
  hasSecret: boolean;
  consoleUrl: string;
}

export interface EmailFolder {
  id: string;
  accountId: string;
  name: string;
  /** Normalized across providers: "inbox", "sent", "spam" and so on. */
  role: string;
  count: number;
}

export interface EmailMessage {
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
  urgency: EmailUrgency;
  tags: string[];
  spam: boolean;
  summary: string;
}

export interface ReplySuggestion {
  id: string;
  label: string;
  body: string;
}
