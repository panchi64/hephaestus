import { join, relative } from "node:path";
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
  [
    `x = <Button disabledReason="This chat is busy" />;`,
    `x = <Button disabledReason="This thread is busy" onClick={() => open("chat")} />;`,
    '"chat"',
  ],
  [
    `x = { body: "Delete the workspace?" };`,
    `x = { body: draft.body };`,
    "project",
  ],
  [`x = <E reason="No provider" />;`, `x = <E text="No endpoint" />;`, "point"],
  [
    `const PIN_HINT = "Named in every conversation";`,
    `const PIN_KEY = "conversation";`,
    "thread",
  ],
  [
    `function levelLabel(s) { switch (s) { case 1: return "WORKSPACE WRITE"; } }`,
    `function levelKey(s) { return "workspace"; }`,
    "project",
  ],
  [
    `const rowHint = (n) => (n ? "Embedding model" : "");`,
    `const rowHint = (n) => (n ? "Search & memory model" : "");`,
    "Sub-agent",
  ],
  [`x = at.getHours();`, `x = at.getDate();`, "12-hour"],
  [`x = at.getUTCMinutes();`, `x = clockTime(at);`, "12-hour"],
  [`x = at.toDateString();`, `x = shortDate(at);`, "clockTime"],
  [`x = at.toUTCString();`, `x = at.toISOString();`, "clockTime"],
  [`x = (err as Error).message;`, `x = errorText(err);`, "errorText"],
  [`x = String(err);`, `x = String(count);`, "errorText"],
  [`x = <dialog open />;`, `x = <Modal title="Edit" />;`, "Modal"],
  [`el.showModal();`, `el.show();`, "Modal"],
  [
    `addEventListener("keydown", onKey);`,
    `addEventListener("resize", f);`,
    "~/lib/keymap",
  ],
  [
    `document.body.addEventListener("keyup", onKey);`,
    `panel.addEventListener("keyup", onKey);`,
    "~/lib/keymap",
  ],
  [`window.onkeydown = onKey;`, `window.onresize = f;`, "~/lib/keymap"],
  [
    `const WORDS = { "running": "RUNNING" };`,
    `const TONES = { "running": "info" };`,
    "runStateSpec",
  ],
  [
    `void go().finally(() => toast.success("Saved"));`,
    `void go().then(() => toast.success("Saved")).finally(done);`,
    "finally",
  ],
  [
    `async function f() { await add(); if (ok) props.onClose(); }`,
    `async function f() { await add(); if (id && sent.here()) props.onClose(); }`,
    "createFormSave",
  ],
  [
    `async function f() { if (await add()) { props.onClose(); } }`,
    `function f() { if (empty) props.onClose(); }`,
    "createFormSave",
  ],
  [
    `void add().then(() => props.onClose());`,
    `void add().then(() => { if (sent.here()) props.onClose(); });`,
    "createFormSave",
  ],
  [
    `void add().then(props.onClose);`,
    `void discardThen(dirty(), props.onClose);`,
    "createFormSave",
  ],
  [
    `x = <p class="px-3 font-mono">{id}</p>;`,
    `x = <Text variant="micro" class="px-3 font-medium text-bright">{id}</Text>;`,
    "variant",
  ],
  [
    `x = <p class={cx("px-3", on() ? "md:text-[10px]" : "")} />;`,
    `x = <p class={cx("text-right", on() ? "text-info" : "text-dim")} />;`,
    "variant",
  ],
  [`x = <b class="uppercase" />;`, `x = <b class="truncate" />;`, "variant"],
  [`x = <div class="rounded-md" />;`, `x = <div class="border" />;`, "square"],
  [`x = <div class="hover:shadow-1" />;`, `x = <Panel />;`, "flat"],
  [
    `x = <Page title="Email" actions={<Button size="sm">Compose</Button>} />;`,
    `x = <Page title="Email" actions={<Button>Compose</Button>}><Button size="sm" /></Page>;`,
    "one size",
  ],
  [
    `x = <Text>+{diff.added} −{diff.removed}</Text>;`,
    `x = <DiffBar added={diff.added} removed={diff.removed} />;`,
    "DiffBar",
  ],
  [
    "stat = `+${diff.added} −${diff.removed}`;",
    "more = `+${hidden} more`;",
    "DiffBar",
  ],
  [`x = <span>⠿</span>;`, `x = <WorkPattern kind="read" />;`, "WorkPattern"],
];

/** Mono for something to read, and the same thing set right. */
const VOICE: [bad: string, good: string][] = [
  [
    `x = <Text variant="micro">Runs when the server starts again</Text>;`,
    `x = <Text variant="caption">Runs when the server starts again</Text>;`,
  ],
  [
    `x = <Text variant="label">{on() ? "Kept here." : "Not set"}</Text>;`,
    `x = <Text variant="label">{on() ? "Kept here" : "Not set"}</Text>;`,
  ],
  [
    `x = <Text variant="micro">{plugin.description}</Text>;`,
    `x = <Text variant="micro">{plugin.version}</Text>;`,
  ],
];

test.each(VOICE)("rejects a sentence in mono: %s", async (bad, good) => {
  const sentences = async (code: string) => {
    const [result] = await eslint.lintText(code, { filePath: SCREEN });
    return result!.messages.filter((m) => m.ruleId === "hephaestus/voice");
  };
  expect(await sentences(bad)).toHaveLength(1);
  expect(await sentences(good)).toEqual([]);
});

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
  const excepted = new Set(BANS.flatMap((ban) => Object.keys(ban.allow ?? {})));
  const results = await strict.lintFiles([...excepted]);
  const stale: string[] = [];
  for (const ban of BANS)
    for (const path of Object.keys(ban.allow ?? {})) {
      const glob = new Bun.Glob(path);
      const found = results
        .filter((r) => glob.match(relative(cwd, r.filePath)))
        .flatMap((r) => r.messages);
      const excused = found.some((m) =>
        "rule" in ban ? m.ruleId === ban.rule : m.message === ban.message,
      );
      if (!excused)
        stale.push(`${path}: ${"rule" in ban ? ban.rule : ban.message}`);
    }
  expect(stale).toEqual([]);
});
