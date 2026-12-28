/** The account form's fields, presets, checks and mapping to what the backend stores. */

import type { AccountInput, EmailAccount, SignInService } from "./model";

/** What the "Account type" picker offers. */
export type AccountKind =
  SignInService | "gmail" | "icloud" | "fastmail" | "imap" | "jmap";

export const ACCOUNT_KINDS: { value: AccountKind; label: string }[] = [
  { value: "google", label: "Google (sign in)" },
  { value: "microsoft", label: "Microsoft (sign in)" },
  { value: "gmail", label: "Gmail (app password)" },
  { value: "icloud", label: "iCloud" },
  { value: "fastmail", label: "Fastmail" },
  { value: "imap", label: "Other (IMAP)" },
  { value: "jmap", label: "JMAP" },
];

export const SERVICE_LABEL: Record<SignInService, string> = {
  google: "Google",
  microsoft: "Microsoft",
};

export type SmtpSecurity = "starttls" | "tls";

export interface AccountForm {
  name: string;
  address: string;
  password: string;
  imapHost: string;
  imapPort: string;
  smtpHost: string;
  smtpPort: string;
  smtpSecurity: SmtpSecurity;
  username: string;
  sessionUrl: string;
}

const BLANK: AccountForm = {
  name: "",
  address: "",
  password: "",
  imapHost: "",
  imapPort: "993",
  smtpHost: "",
  smtpPort: "587",
  smtpSecurity: "starttls",
  username: "",
  sessionUrl: "",
};

const PRESETS: Partial<Record<AccountKind, Partial<AccountForm>>> = {
  gmail: { imapHost: "imap.gmail.com", smtpHost: "smtp.gmail.com" },
  icloud: { imapHost: "imap.mail.me.com", smtpHost: "smtp.mail.me.com" },
  fastmail: {
    imapHost: "imap.fastmail.com",
    smtpHost: "smtp.fastmail.com",
    smtpPort: "465",
    smtpSecurity: "tls",
  },
};

export function signInService(kind: AccountKind): SignInService | null {
  return kind === "google" || kind === "microsoft" ? kind : null;
}

/** The form after picking `kind`: what the operator typed about themselves stays, and the
 *  servers become the type's own. */
export function withKind(form: AccountForm, kind: AccountKind): AccountForm {
  const { name, address, password } = form;
  return { ...BLANK, ...PRESETS[kind], name, address, password };
}

export function blankForm(kind: AccountKind): AccountForm {
  return withKind(BLANK, kind);
}

/** The type an account is edited as, or null when only its name can change. */
export function editableKind(account: EmailAccount): "imap" | "jmap" | null {
  if (account.signsIn) return null;
  return account.provider === "imap" || account.provider === "jmap"
    ? account.provider
    : null;
}

const text = (value: unknown, fallback = ""): string =>
  typeof value === "string" || typeof value === "number"
    ? String(value)
    : fallback;

export function formOf(account: EmailAccount): AccountForm {
  const { config } = account;
  return {
    name: account.name,
    address: account.address,
    password: "",
    imapHost: text(config.imap_host),
    imapPort: text(config.imap_port, BLANK.imapPort),
    smtpHost: text(config.smtp_host),
    smtpPort: text(config.smtp_port, BLANK.smtpPort),
    smtpSecurity: config.smtp_ssl === true ? "tls" : "starttls",
    username: text(config.username),
    sessionUrl: text(config.session_url),
  };
}

export type FormProblems = Partial<Record<keyof AccountForm, string>>;

const isPort = (value: string): boolean =>
  /^\d+$/.test(value.trim()) && Number(value) >= 1 && Number(value) <= 65535;

const isWebAddress = (value: string): boolean =>
  /^https?:$/.test(URL.parse(value.trim())?.protocol ?? "");

/** What stops the form from being saved, by field. `stored` is whether a password is
 *  already saved, so a blank one can stay blank. */
export function formProblems(
  form: AccountForm,
  kind: AccountKind,
  stored: boolean,
): FormProblems {
  const problems: FormProblems = {};
  if (!/^\S+@\S+$/.test(form.address.trim()))
    problems.address = "Enter the full email address.";
  if (!stored && form.password === "")
    problems.password =
      kind === "jmap" ? "Enter the API token." : "Enter the password.";
  if (kind === "jmap") {
    if (!isWebAddress(form.sessionUrl))
      problems.sessionUrl = "Enter an address that starts with https://.";
    return problems;
  }
  if (form.imapHost.trim() === "") problems.imapHost = "Enter the server.";
  if (form.smtpHost.trim() === "") problems.smtpHost = "Enter the server.";
  if (!isPort(form.imapPort)) problems.imapPort = "Enter a port number.";
  if (!isPort(form.smtpPort)) problems.smtpPort = "Enter a port number.";
  return problems;
}

/** What to store. `kept` is the account's current config, whose keys the form doesn't
 *  show stay as they are. */
export function toInput(
  form: AccountForm,
  kind: AccountKind,
  kept: Record<string, unknown> = {},
): AccountInput {
  const config: Record<string, unknown> = { ...kept };
  if (kind === "jmap") {
    config.session_url = form.sessionUrl.trim();
  } else {
    config.imap_host = form.imapHost.trim();
    config.imap_port = Number(form.imapPort);
    config.smtp_host = form.smtpHost.trim();
    config.smtp_port = Number(form.smtpPort);
    config.smtp_ssl = form.smtpSecurity === "tls";
    if (form.username.trim()) config.username = form.username.trim();
    else delete config.username;
  }
  const address = form.address.trim();
  return {
    name: form.name.trim() || address,
    address,
    config,
    ...(form.password ? { password: form.password } : {}),
  };
}

const PROVIDER_LABEL: Record<string, string> = {
  gmail: "Google",
  graph: "Microsoft",
  imap: "IMAP",
  jmap: "JMAP",
};

export function accountTypeLabel(account: EmailAccount): string {
  return PROVIDER_LABEL[account.provider] ?? account.provider;
}

/** The service an account signs in with, or null for a password account. */
export function accountService(account: EmailAccount): SignInService | null {
  if (!account.signsIn) return null;
  return account.provider === "graph" ? "microsoft" : "google";
}
