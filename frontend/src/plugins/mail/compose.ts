import type { EmailMessage } from "./model";

export interface ComposeFields {
  to: string;
  subject: string;
  body: string;
}

/** What a compose drawer opens with. */
export interface ComposeStart extends ComposeFields {
  accountId: string;
  /** What the reply needs of the email it answers, which can leave the folder before it is
   *  sent. Null for a new message. */
  replyTo: Pick<EmailMessage, "messageId"> | null;
}

export function newMessage(accountId: string): ComposeStart {
  return { accountId, replyTo: null, to: "", subject: "", body: "" };
}

export function replyTo(message: EmailMessage, body = ""): ComposeStart {
  return {
    accountId: message.accountId,
    replyTo: { messageId: message.messageId },
    to: message.from,
    subject: replySubject(message.subject),
    body,
  };
}

export function replySubject(subject: string): string {
  return /^re:/i.test(subject) ? subject : `Re: ${subject}`;
}

/** Whether the operator typed something; prefilled text alone is not a draft. */
export function hasEdits(start: ComposeStart, fields: ComposeFields): boolean {
  return (
    fields.to !== start.to ||
    fields.subject !== start.subject ||
    fields.body !== start.body
  );
}

/** A shape check for immediate feedback; the backend is the authority. */
export function recipientError(to: string): string {
  if (!to.trim()) return "Add a recipient";
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(to.trim())
    ? ""
    : "That isn't an email address";
}
