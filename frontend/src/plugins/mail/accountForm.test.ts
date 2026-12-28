import { describe, expect, test } from "bun:test";
import {
  blankForm,
  editableKind,
  formOf,
  formProblems,
  toInput,
  withKind,
} from "./accountForm";
import type { EmailAccount } from "./model";

const account = (over: Partial<EmailAccount> = {}): EmailAccount => ({
  id: "a1",
  name: "Work",
  address: "ada@example.org",
  provider: "imap",
  signsIn: false,
  config: {
    imap_host: "imap.example.org",
    imap_port: 993,
    smtp_host: "smtp.example.org",
    smtp_port: 465,
    smtp_ssl: true,
    display_name: "Ada",
  },
  enabled: true,
  failure: null,
  ...over,
});

describe("presets", () => {
  test("fill in the servers and keep what was typed", () => {
    const typed = {
      ...blankForm("imap"),
      address: "ada@fastmail.com",
      password: "pw",
      imapHost: "typed.example.org",
    };
    const form = withKind(typed, "fastmail");
    expect(form).toMatchObject({
      address: "ada@fastmail.com",
      password: "pw",
      imapHost: "imap.fastmail.com",
      smtpPort: "465",
      smtpSecurity: "tls",
    });
    expect(formProblems(form, "fastmail", false)).toEqual({});
  });
});

describe("formProblems", () => {
  test("names each field that is missing or wrong", () => {
    const form = { ...blankForm("imap"), address: "ada", imapPort: "99999" };
    expect(Object.keys(formProblems(form, "imap", false)).toSorted()).toEqual([
      "address",
      "imapHost",
      "imapPort",
      "password",
      "smtpHost",
    ]);
  });

  test("lets a saved password stay blank", () => {
    expect(formProblems(formOf(account()), "imap", true)).toEqual({});
  });

  test("asks a JMAP account for an https address and nothing about servers", () => {
    const form = { ...blankForm("jmap"), address: "a@b.c", password: "t" };
    const at = (sessionUrl: string) =>
      Object.keys(formProblems({ ...form, sessionUrl }, "jmap", false));
    expect(at("api.example.org")).toEqual(["sessionUrl"]);
    expect(at("http://api.example.org/session")).toEqual(["sessionUrl"]);
    expect(at("https://api.example.org/session")).toEqual([]);
  });
});

describe("toInput", () => {
  test("round-trips an account and keeps the settings the form doesn't show", () => {
    const stored = account();
    expect(toInput(formOf(stored), "imap", stored.config)).toEqual({
      name: "Work",
      address: "ada@example.org",
      config: stored.config,
    });
  });

  test("sends a typed password, and drops a cleared user name", () => {
    const stored = account({ config: { username: "ada" } });
    const form = { ...formOf(stored), username: " ", password: " p w " };
    const input = toInput(form, "imap", stored.config);
    expect(input.password).toBe(" p w ");
    expect(input.config).not.toHaveProperty("username");
  });

  test("names an unnamed account after its address", () => {
    const form = { ...blankForm("jmap"), address: " ada@example.org " };
    expect(toInput(form, "jmap").name).toBe("ada@example.org");
  });
});

test("an account that signs in can only be renamed", () => {
  expect(editableKind(account())).toBe("imap");
  expect(
    editableKind(account({ provider: "gmail", signsIn: true })),
  ).toBeNull();
  expect(editableKind(account({ provider: "fixture" }))).toBeNull();
});
