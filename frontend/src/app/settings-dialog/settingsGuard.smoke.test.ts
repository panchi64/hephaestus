/**
 * An unsaved edit in the settings dialog while the page beneath it changes URL on its own:
 * a new thread takes its id when the first `POST /chat` answers. The real app over a stub
 * backend that holds that answer.
 */
import { afterEach, beforeEach, expect, test } from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";
import {
  EMPTY_WORKSPACE,
  json,
  OPENING,
  silentStream,
  useStandInBackend,
} from "../../../test/standInBackend";

const NOW = "2026-12-22T10:00:00Z";
const THREAD = {
  id: "made",
  title: "Made here",
  private: false,
  created_at: NOW,
  updated_at: NOW,
  message_count: 1,
  preview: null,
  model: null,
};
const WORKFLOW = {
  id: "w1",
  name: "review",
  title: "Review",
  description: "Reads the diff",
  body: "Read the diff.",
  argumentHint: null,
  enabled: true,
  createdAt: NOW,
  updatedAt: NOW,
};

let posts = 0;
let made = false;
let answered = Promise.withResolvers<void>();

async function answer(pathname: string): Promise<Response | undefined> {
  if (pathname === "/conversations") return json(made ? [THREAD] : []);
  if (pathname === "/chat") {
    posts++;
    await answered.promise;
    made = true;
    return json({ conversation_id: THREAD.id, run_id: "run" });
  }
  if (pathname === "/runs/run/events") return silentStream();
  if (made && pathname === `/conversations/${THREAD.id}`)
    return json({
      ...THREAD,
      messages: [],
      context: null,
      permission_level: "auto",
    });
}

const CHAT_SETTINGS = {
  auto_compact_enabled: true,
  auto_compact_threshold: 0.8,
  work_summary_idle_minutes: 15,
  context_warn_threshold: 0.75,
  context_alert_threshold: 0.9,
  first_token_timeout_s: null,
  inactivity_timeout_s: 120,
  subagent_max_concurrent: null,
};

useStandInBackend(
  {
    ...OPENING,
    ...EMPTY_WORKSPACE,
    "/commands/workflows": [WORKFLOW],
    "/chat/settings": CHAT_SETTINGS,
  },
  answer,
);
const ORIGIN = useDevServer();

let view: Bun.WebView;
const js = <T>(source: string): Promise<T> => view.evaluate<T>(source);
const until = (what: string, source: string): Promise<void> =>
  waitFor(what, async () => Boolean(await js(source)), 20_000);
const button = (label: string): string =>
  `[...document.querySelectorAll('[role="dialog"] button')].findLast((b) => b.textContent.trim() === ${JSON.stringify(label)})`;
const type = (field: string, text: string): Promise<unknown> =>
  js(`(() => {
    const field = ${field};
    field.focus();
    field.value = ${JSON.stringify(text)};
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);

const COMPOSER = "document.querySelector('main textarea')";
const EDITOR = `document.querySelector('[role="dialog"] textarea')`;
const ASKING = `[...document.querySelectorAll('[role="dialog"] header')].some((h) => h.textContent === 'Discard your changes?')`;
const SETTINGS = "new URLSearchParams(location.search).get('settings')";

/** Sends the first message of a new thread, then edits a workflow over it while the
 *  backend still holds its answer. */
async function editOverUnansweredThread(): Promise<void> {
  await view.navigate(`${ORIGIN}/chat/new`);
  await until("the composer", `!!${COMPOSER}`);
  await type(COMPOSER, "Hello there");
  await Bun.sleep(100);
  await js(
    `${COMPOSER}.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", metaKey: true, bubbles: true, cancelable: true }))`,
  );
  await waitFor("the send", async () => posts === 1, 5_000);
  await js(
    `document.dispatchEvent(new KeyboardEvent("keydown", { key: "?", code: "", shiftKey: true, bubbles: true }))`,
  );
  await until("settings", `!!${button("Workflows")}`);
  await js(`${button("Workflows")}.click()`);
  const row = `[...document.querySelectorAll('[role="dialog"] button')].find((b) => b.textContent.includes("Reads the diff"))`;
  await until("the workflow", `!!${row}`);
  await js(`${row}.click()`);
  await until("the editor", `!!${EDITOR}`);
  await type(EDITOR, "Read it twice.");
  await until(
    "the unsaved mark",
    `!!document.querySelector('[role="dialog"] [title="Unsaved changes"]')`,
  );
  expect(await js<string>("location.pathname")).toBe("/chat/new");
}

beforeEach(() => {
  posts = 0;
  made = false;
  answered = Promise.withResolvers();
  view = new Bun.WebView({ headless: true, width: 1440, height: 900 });
});

afterEach(async () => {
  const reported = await js<{ code: string }[]>(
    "globalThis.__SOLID_DIAGNOSTIC_STACKS__",
  );
  view.close();
  expect(reported).toEqual([]);
});

test("a new thread taking its id leaves the edit over it alone, and still guarded", async () => {
  await editOverUnansweredThread();
  await js(`void (window.editor = ${EDITOR})`);
  answered.resolve();
  await until("the thread's URL", "location.pathname === '/chat/made'");
  await Bun.sleep(300);
  expect(await js<boolean>(ASKING)).toBe(false);
  expect(await js<string>(SETTINGS)).toBe("workflows");
  expect(await js<boolean>("window.editor.isConnected")).toBe(true);
  expect(await js<string>("window.editor.value")).toBe("Read it twice.");
  expect(await js<boolean>("document.activeElement === window.editor")).toBe(
    true,
  );

  await view.press("Escape");
  await until("the question", ASKING);
  expect(await js<string>(SETTINGS)).toBe("workflows");
}, 120_000);

test("a narrow dialog shows one column, and leaving a typed field asks once", async () => {
  const field = `document.querySelector('[role="dialog"] input[aria-label="Inactivity timeout"]')`;
  const nav = `!!document.querySelector('[role="dialog"] nav')`;
  const close = `document.querySelector('[aria-label="Close settings"]')`;
  // In this order: Chromium has no window to resize before its first page.
  await view.navigate(`${ORIGIN}/calendar?settings=chat`);
  await view.resize(420, 900);
  await until("the section", `!!${field}`);
  expect(await js<boolean>(nav)).toBe(false);

  await type(field, "90");
  await js(`${button("All settings")}.click()`);
  await until("the question", ASKING);
  await js(`${button("Keep editing")}.click()`);
  await until("the question to go", `!(${ASKING})`);
  expect(await js<string>(`${field}.value`)).toBe("90");

  await js(`${close}.click()`);
  await until("the question", ASKING);
  await js(`${button("Discard")}.click()`);
  await until("settings to close", `${SETTINGS} === null`);
  await Bun.sleep(300);
  expect(await js<boolean>(ASKING)).toBe(false);

  await view.navigate(`${ORIGIN}/calendar?settings=all`);
  await until("the list", nav);
  await js(`${button("Chat")}.click()`);
  await until("the section", `!!${field}`);
  expect(await js<boolean>(nav)).toBe(false);
}, 120_000);

test("discarding after the thread took its id closes settings over that thread", async () => {
  await editOverUnansweredThread();
  await view.press("Escape");
  await until("the question", ASKING);
  answered.resolve();
  await until("the thread's URL", "location.pathname === '/chat/made'");
  expect(await js<boolean>(ASKING)).toBe(true);
  await js(`${button("Discard")}.click()`);
  await until("settings to close", `${SETTINGS} === null`);
  await Bun.sleep(300);
  expect(await js<string>("location.pathname")).toBe("/chat/made");
}, 120_000);
