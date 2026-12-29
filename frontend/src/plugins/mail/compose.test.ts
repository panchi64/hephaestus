import { describe, expect, test } from "bun:test";
import {
  hasEdits,
  newMessage,
  recipientError,
  replySubject,
  replyTo,
} from "./compose";
import type { EmailMessage } from "./model";

const message: EmailMessage = {
  id: "m1",
  accountId: "a1",
  folderId: "INBOX",
  from: "ada@example.com",
  fromName: "Ada",
  to: [],
  subject: "Invoice",
  snippet: "",
  body: "",
  receivedAt: "2026-01-01T00:00:00Z",
  read: true,
  urgency: "normal",
  tags: [],
  labels: [],
  spam: false,
  summary: "",
  messageId: "<m1@example.com>",
};

describe("compose drafts", () => {
  test("prefilled text is not a draft until the operator types", () => {
    const start = replyTo(message, "Suggested text");
    expect(hasEdits(start, start)).toBe(false);
    expect(hasEdits(start, { ...start, body: "Mine" })).toBe(true);
    expect(hasEdits(newMessage("a1"), { to: "x", subject: "", body: "" })).toBe(
      true,
    );
  });

  test("a reply goes to the sender and prefixes the subject once", () => {
    expect(replyTo(message)).toMatchObject({
      replyTo: { messageId: "<m1@example.com>" },
      to: "ada@example.com",
      subject: "Re: Invoice",
    });
    expect(replySubject("RE: Invoice")).toBe("RE: Invoice");
  });

  test("recipient shape", () => {
    expect(recipientError("")).toBe("Add a recipient");
    expect(recipientError("ada")).toBe("That isn't an email address");
    expect(recipientError(" ada@example.com ")).toBe("");
  });
});
