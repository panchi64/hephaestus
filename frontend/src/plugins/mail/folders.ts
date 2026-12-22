import type { EmailFolder } from "./model";

/** The folder an account opens on: its inbox, else its first; "" while unknown. */
export function inboxFolderId(
  folders: EmailFolder[],
  accountId: string,
): string {
  const own = folders.filter((f) => f.accountId === accountId);
  return (own.find((f) => f.role === "inbox") ?? own[0])?.id ?? "";
}
