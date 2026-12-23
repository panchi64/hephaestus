import { describe, expect, test } from "bun:test";
import { inboxFolderId } from "./folders";

const folder = (id: string, role: string, accountId = "a1") => ({
  id,
  accountId,
  name: id,
  role,
  count: 0,
});

describe("inboxFolderId", () => {
  test("picks this account's inbox, not the first folder listed", () => {
    const folders = [
      folder("Other", "inbox", "a2"),
      folder("Archive", "archive"),
      folder("INBOX", "inbox"),
    ];
    expect(inboxFolderId(folders, "a1")).toBe("INBOX");
  });

  test("falls back to the first folder, then to none", () => {
    expect(inboxFolderId([folder("Sent", "sent")], "a1")).toBe("Sent");
    expect(inboxFolderId([], "a1")).toBe("");
  });
});
