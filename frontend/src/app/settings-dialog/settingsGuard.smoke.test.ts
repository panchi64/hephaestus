/**
 * An unsaved edit in the settings dialog while the page beneath it changes URL on its own:
 * a new thread takes its id when the first `POST /chat` answers. The real app over a stub
 * backend that holds that answer.
 */
import { afterAll, afterEach, beforeEach, expect, test } from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
  "access-control-allow-methods": "*",
};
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

const FIXED: Record<string, unknown> = {
  "/auth/status": {
    initialized: true,
    unlocked: true,
    auth_enabled: false,
    db_missing: false,
    workspace: "open",
    workspace_failure: null,
  },
  "/onboarding": { completed: true },
  "/private/status": {
    pin_set: false,
    unlocked: false,
    relock_at: null,
    relock_minutes: 15,
  },
  "/projects": { projects: [], activeId: null },
  "/models/roles": {},
  "/models/endpoints": [],
  "/models/providers": [],
  "/plugins": [],
  "/agents": [],
  "/commands/workflows": [WORKFLOW],
  "/notifications": { items: [], unread_count: 0, next_cursor: null },
};

let posts = 0;
let made = false;
let answered = Promise.withResolvers<void>();

async function answer(request: Request): Promise<Response> {
  const json = (body: unknown, status = 200) =>
    Response.json(body, { status, headers: CORS });
  if (request.method === "OPTIONS") return json(null);
  const { pathname } = new URL(request.url);
  if (pathname in FIXED) return json(FIXED[pathname]);
  if (pathname === "/conversations") return json(made ? [THREAD] : []);
  if (pathname === "/chat") {
    posts++;
    await answered.promise;
    made = true;
    return json({ conversation_id: THREAD.id, run_id: "run" });
  }
  if (pathname === "/runs/run/events")
    return new Response(new ReadableStream({ start() {} }), {
      headers: { ...CORS, "content-type": "text/event-stream" },
    });
  if (made && pathname === `/conversations/${THREAD.id}`)
    return json({
      ...THREAD,
      messages: [],
      context: null,
      permission_level: "auto",
    });
  return json({ detail: "not found" }, 404);
}

const backend = Bun.serve({ port: 0, idleTimeout: 0, fetch: answer });
process.env.PUBLIC_API_BASE = `http://127.0.0.1:${backend.port}`;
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

afterAll(() => {
  delete process.env.PUBLIC_API_BASE;
  void backend.stop(true);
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
