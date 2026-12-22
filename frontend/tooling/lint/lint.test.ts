import { join } from "node:path";
import { expect, test } from "bun:test";
import { ESLint } from "eslint";
import { BANS, banConfigs } from "./bans";

const cwd = join(import.meta.dir, "../..");
const eslint = new ESLint({ cwd });
const messages = BANS.flatMap((ban) => ("rule" in ban ? [] : [ban.message]));

/** The bans `code` breaks, as if it were the file at `filePath`. */
async function broken(code: string, filePath: string): Promise<string[]> {
  const [result] = await eslint.lintText(code, { filePath });
  return result!.messages.flatMap((m) =>
    m.fatal || messages.includes(m.message) ? [m.message] : [],
  );
}

const SCREEN = "src/features/health/screens/Example.tsx";

/** A mistake, its corrected form, and a phrase from the message. */
const CASES: [bad: string, good: string, says: string][] = [
  [`x = at.toLocaleTimeString([]);`, `x = clockTime(at);`, "clockTime"],
  [`x = at.toLocaleString();`, `x = dateTime(at);`, "dateTime"],
  [
    `f = new Intl.DateTimeFormat("en-GB");`,
    `zone = Intl.DateTimeFormat().resolvedOptions().timeZone;`,
    "~/lib/format",
  ],
  [`x = <div role="dialog" />;`, `x = <div role="status" />;`, "Modal"],
  [
    `x = <div role={open() ? "alertdialog" : undefined} />;`,
    `x = <Modal title="Edit" />;`,
    "Modal",
  ],
  [`x = <div aria-modal="true" />;`, `x = <Drawer title="Edit" />;`, "Drawer"],
  [
    `window.addEventListener("keydown", onKey);`,
    `el.addEventListener("keydown", onKey); window.addEventListener("focus", f);`,
    "~/lib/keymap",
  ],
  [
    `why = err instanceof Error ? err.message : "Sync failed";`,
    `why = isApiError(err) ? err.detail : "Couldn't sync."; hint = errorText(err);`,
    "errorText",
  ],
  [
    `const WORDS = { running: { tone: "info", label: "Running" } };`,
    `const TONES = { running: "info", ok: "nominal" };`,
    "runStateSpec",
  ],
  [
    `const WORDS = { running: "RUNNING" };`,
    `word = runStateSpec("running").word;`,
    "runStateSpec",
  ],
  [
    `type S = "running" | "queued";`,
    `type S = "idle" | "running" | "done";`,
    "~/lib/runState",
  ],
  [
    `void navigator.clipboard.writeText(v); toast.success("Copied");`,
    `copyToClipboard(v, "Password");`,
    "copyToClipboard",
  ],
  [
    `async function f() { try { await go(); } finally { toast.success("Saved"); } }`,
    `async function f() { try { await go(); toast.success("Saved"); } finally { done(); } }`,
    "finally",
  ],
  [
    `async function f() { try { await add(); toast.success("Added"); props.onClose(); } catch { fail(); } }`,
    `async function f() { try { await add(); if (sent.here()) props.onClose(); } finally { sent.done(); } }`,
    "createFormSave",
  ],
  [
    `navigate("/routines");`,
    `navigate("/tasks" satisfies PagePath); x = <a href="/" />; y = <a href="https://a.example" />;`,
    "PagePath",
  ],
  ["navigate(`/calender?x=${day}`);", "navigate(to.path);", "PagePath"],
  [
    `x = <Button href={"/tasks"} />;`,
    `x = <Button href={page} />;`,
    "PagePath",
  ],
  [
    `x = <p>Start a conversation</p>;`,
    `x = <p class="conversation">{conversation.title}</p>;`,
    "thread",
  ],
  [
    `x = <Tooltip label={busy() ? "Wait" : \`Delete conversation \${n}\`} />;`,
    `x = <Tooltip label={conversation.title} />;`,
    "thread",
  ],
  [
    `toast.error(errorMessage(err, "Unable to delete the conversation."));`,
    `void api.get("/conversations"); toast.error(errorMessage(err, "conversation"));`,
    "thread",
  ],
  [
    `toastError(err, "Unable to rewind the conversation.");`,
    `report(err, "conversation");`,
    "thread",
  ],
  [
    `x = plural(n, "conversation");`,
    `x = groupBy(n, "conversation");`,
    "thread",
  ],
  [
    `void confirm({ title: "Delete every chat?", confirmLabel: "Delete" });`,
    `x = [<Panel label="Chat" />, <Panel label="Chat model" />, "Set the chat model"];`,
    '"chat"',
  ],
  [`x = <b>Session actions</b>;`, `x = <b>End browser session</b>;`, "session"],
  [`x = <b>2 automata</b>;`, `x = <b>2 sub-agents</b>;`, "sub-agent"],
  [`x = <b>The agent waits</b>;`, `x = <b>An agent waits</b>;`, "Talos"],
  [
    `x = <i title="Add directory" />;`,
    `x = <i title="Add folder" />;`,
    "folder",
  ],
  [`x = <b>No workspace yet</b>;`, `x = <b>No project yet</b>;`, "project"],
  [
    `x = <F hint="Check the provider." />;`,
    `x = <F label="Provider" hint="Add a search provider" />;`,
    "endpoint",
  ],
  [
    `x = <F title="Helper models" />;`,
    `x = <F title="Models" />;`,
    "Sub-agent",
  ],
  [`x = <b>Folds at 80%</b>;`, `x = <b>Compacts in a folder</b>;`, "compact"],
];

test.each(CASES)("rejects %s", async (bad, good, says) => {
  const found = await broken(bad, SCREEN);
  expect(found).toHaveLength(1);
  expect(found[0]).toContain(says);
  expect(await broken(good, SCREEN)).toEqual([]);
});

test("an exception lifts only its own bans", async () => {
  const code = `x = <div role="dialog">{at.toLocaleString()}</div>;`;
  expect(await broken(code, SCREEN)).toHaveLength(2);
  expect(await broken(code, "src/ui/components/Example.tsx")).toEqual([
    expect.stringContaining("clockTime"),
  ]);
});

test("an inline comment can't lift a ban", async () => {
  const code = `// eslint-disable-next-line\nx = at.toLocaleString();`;
  expect(await broken(code, SCREEN)).toHaveLength(1);
});

test("every exception still has something to excuse", async () => {
  const strict = new ESLint({
    cwd,
    overrideConfig: banConfigs(
      BANS.map((ban) => ({ ...ban, allow: undefined })),
    ),
  });
  const stale: string[] = [];
  for (const ban of BANS)
    for (const path of Object.keys(ban.allow ?? {})) {
      const found = (await strict.lintFiles([path])).flatMap((r) => r.messages);
      const excused = found.some((m) =>
        "rule" in ban ? m.ruleId === ban.rule : m.message === ban.message,
      );
      if (!excused)
        stale.push(`${path}: ${"rule" in ban ? ban.rule : ban.message}`);
    }
  expect(stale).toEqual([]);
});
