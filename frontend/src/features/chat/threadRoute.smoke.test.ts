/**
 * Threads by URL in the real app: the browser's own history, the router, and a room that
 * must not remount between threads, over a stub backend. The rules behind it are covered
 * by `threadRoute.test.ts` and `threadRoute.reactive.test.ts`.
 */
import { afterAll, afterEach, beforeEach, expect, test } from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";

interface Thread {
  id: string;
  title: string | null;
  private: boolean;
}

let threads: Thread[] = [];
let unlocked = true;
let sent: {
  prompt?: string;
  conversation_id?: string;
  private?: boolean;
  attachment_ids?: string[];
}[] = [];
let stops = 0;
/** While set, `POST /chat` and a run's cancel wait for it. */
let held: PromiseWithResolvers<void> | null = null;
let refusing = false;

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
  "access-control-allow-methods": "*",
};
const json = (body: unknown, status = 200): Response =>
  Response.json(body, { status, headers: CORS });

const row = (t: Thread) => ({
  ...t,
  created_at: "2026-12-22T10:00:00Z",
  updated_at: "2026-12-22T10:00:00Z",
  message_count: 1,
  preview: null,
  model: null,
});

const privateStatus = () => ({
  pin_set: true,
  unlocked,
  relock_at: null,
  relock_minutes: 15,
});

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
  "/projects": { projects: [], activeId: null },
  "/models/roles": {},
  "/notifications": { items: [], unread_count: 0, next_cursor: null },
};

const UPLOAD = {
  id: "u1",
  filename: "roof.txt",
  mime: "text/plain",
  sizeBytes: 5,
  status: "done",
  vision: false,
  extractor: null,
  extractedText: null,
  hasText: true,
  note: null,
  kbExcluded: false,
  createdAt: "2026-12-22T10:00:00Z",
  updatedAt: "2026-12-22T10:00:00Z",
};

const LISTS = ["/models/endpoints", "/models/providers", "/plugins", "/agents"];

async function answer(request: Request): Promise<Response> {
  if (request.method === "OPTIONS")
    return new Response(null, { headers: CORS });
  const { pathname } = new URL(request.url);
  if (pathname in FIXED) return json(FIXED[pathname]);
  if (LISTS.includes(pathname)) return json([]);
  if (pathname === "/private/status") return json(privateStatus());
  if (pathname === "/private/lock") {
    unlocked = false;
    return json(privateStatus());
  }
  if (pathname === "/private/unlock") {
    unlocked = true;
    return json(privateStatus());
  }
  if (pathname === "/conversations")
    return json(threads.filter((t) => unlocked || !t.private).map(row));
  if (pathname === "/chat") {
    const body = (await request.json()) as (typeof sent)[number];
    sent.push(body);
    if (held) await held.promise;
    if (refusing) return json({ detail: "No model answered." }, 503);
    const id = body.conversation_id ?? "made";
    if (!threads.some((t) => t.id === id))
      threads = [{ id, title: "Made here", private: false }, ...threads];
    return json({ conversation_id: id, run_id: "run" });
  }
  if (pathname === "/uploads")
    return json(request.method === "POST" ? UPLOAD : [UPLOAD]);
  if (pathname.endsWith("/cancel")) {
    stops++;
    if (held) await held.promise;
    return json({});
  }
  // A run that never says anything: every turn here stays in flight.
  if (pathname.endsWith("/events") && pathname.startsWith("/runs/"))
    return new Response(new ReadableStream({ start() {} }), {
      headers: { ...CORS, "content-type": "text/event-stream" },
    });
  const id = /^\/conversations\/([^/]+)$/.exec(pathname)?.[1];
  const thread = threads.find((t) => t.id === id);
  if (thread?.private && !unlocked)
    return json({ detail: "private_locked" }, 403);
  if (thread)
    return json({
      ...row(thread),
      messages: [
        {
          id: `m-${thread.id}`,
          role: "user",
          content: `Words of ${thread.id}`,
          created_at: "2026-12-22T10:00:00Z",
        },
      ],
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
const shows = (text: string): Promise<void> =>
  until(text, `document.body.innerText.includes(${JSON.stringify(text)})`);
const at = (path: string): Promise<void> =>
  until(path, `location.pathname === ${JSON.stringify(path)}`);
const titled = (title: string): Promise<void> =>
  until(
    `the title ${title}`,
    `document.title === ${JSON.stringify(`${title} · Hephaestus`)}`,
  );
const press = (key: string, mods: string): Promise<unknown> =>
  js(
    `document.dispatchEvent(new KeyboardEvent("keydown", { key: ${JSON.stringify(key)}, code: "", bubbles: true, ${mods} }))`,
  );
const NEW_THREAD = "metaKey: true, ctrlKey: false, shiftKey: true";
const visit = (path: string): Promise<unknown> =>
  view.navigate(`${ORIGIN}${path}`);
const reload = async (): Promise<void> => {
  await js("(window.stale = true) && location.reload()");
  await until(
    "the reloaded composer",
    "!window.stale && !!document.querySelector('main textarea')",
  );
};
/** Notes whether the composer on screen ever leaves the page from here on. */
const watchComposer = (): Promise<unknown> =>
  js(`(() => {
    const field = document.querySelector("main textarea");
    window.composerLeft = false;
    new MutationObserver(() => {
      if (!field.isConnected) window.composerLeft = true;
    }).observe(document.body, { childList: true, subtree: true });
  })()`);
const send = async (text: string): Promise<void> => {
  await js(`(() => {
    const field = document.querySelector("main textarea");
    field.focus();
    field.value = ${JSON.stringify(text)};
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);
  await Bun.sleep(100);
  await js(
    `document.querySelector("main textarea").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", metaKey: true, bubbles: true, cancelable: true }))`,
  );
};

beforeEach(() => {
  threads = [
    { id: "a", title: "Alpha", private: false },
    { id: "b", title: "Beta", private: false },
    { id: "p", title: "Diary", private: true },
  ];
  unlocked = true;
  sent = [];
  stops = 0;
  held = null;
  refusing = false;
  view = new Bun.WebView({ headless: true, width: 1440, height: 900 });
});

afterEach(async () => {
  const reported = await js<{ code: string; stack: string }[]>(
    "globalThis.__SOLID_DIAGNOSTIC_STACKS__",
  );
  view.close();
  expect(reported).toEqual([]);
});

afterAll(() => {
  delete process.env.PUBLIC_API_BASE;
  void backend.stop(true);
});

test("⌘⇧O straight after loading another page opens a new thread", async () => {
  await visit("/calendar");
  await shows("Alpha");
  await press("o", NEW_THREAD);
  await at("/chat/new");
  await titled("New thread");
  await until("the composer", "!!document.querySelector('main textarea')");
  expect(await js<string>("document.body.innerText")).not.toContain("Words of");
}, 120_000);

test("bare /chat becomes the newest thread, and Back steps through threads", async () => {
  await visit("/chat");
  await at("/chat/a");
  await titled("Alpha");
  await shows("Words of a");
  await watchComposer();
  await js("document.querySelector('[data-row-id=\"b\"]').click()");
  await at("/chat/b");
  await titled("Beta");
  await shows("Words of b");
  expect(await js<boolean>("window.composerLeft")).toBe(false);
  await js("history.back()");
  await at("/chat/a");
  await shows("Words of a");
  await js("history.forward()");
  await at("/chat/b");
  await shows("Words of b");
}, 120_000);

test("a new thread's URL takes its id while the first turn runs, and Back leaves chat", async () => {
  await visit("/calendar");
  await shows("Alpha");
  await press("o", NEW_THREAD);
  await until("the composer", "!!document.querySelector('main textarea')");
  await watchComposer();
  await send("Hello there");
  await at("/chat/made");
  await titled("Made here");
  await shows("Hello there");
  expect(sent).toHaveLength(1);
  expect(sent[0]?.conversation_id).toBeUndefined();
  expect(await js<boolean>("window.composerLeft")).toBe(false);
  expect(await js<string>("document.activeElement.tagName")).toBe("TEXTAREA");
  await js("history.back()");
  await at("/calendar");
}, 120_000);

test("a message sent from Home opens its own thread, and a reload doesn't resend it", async () => {
  await visit("/");
  await until("the composer", "!!document.querySelector('main textarea')");
  await send("From home");
  await at("/chat/made");
  await shows("From home");
  await visit("/chat/new");
  await titled("New thread");
  await reload();
  await titled("New thread");
  expect(sent).toHaveLength(1);
}, 120_000);

const typed = (): Promise<string> =>
  js("document.querySelector('main textarea').value");

test("Home's composer is empty after its message is sent", async () => {
  await visit("/");
  await until("the composer", "!!document.querySelector('main textarea')");
  await send("Only once");
  await at("/chat/made");
  await js("history.back()");
  await at("/");
  await until("the composer", "!!document.querySelector('main textarea')");
  await Bun.sleep(200);
  expect(await typed()).toBe("");
  expect(sent).toHaveLength(1);
}, 120_000);

/** Pastes `roof.txt` into the composer. */
async function attachFile(): Promise<void> {
  await js(`(() => {
    const data = new DataTransfer();
    data.items.add(new File(["plans"], "roof.txt", { type: "text/plain" }));
    document.querySelector("main textarea").dispatchEvent(
      new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }),
    );
  })()`);
  await shows("roof.txt");
}

const refilled = (): Promise<void> =>
  until(
    "the message back in the composer",
    `document.querySelector("main textarea")?.value === "Mend the roof"`,
  );

test("a message from Home that is refused is in the next new thread, file and all", async () => {
  refusing = true;
  await visit("/");
  await until("the composer", "!!document.querySelector('main textarea')");
  await attachFile();
  await send("Mend the roof");
  await at("/chat/new");
  await refilled();
  await shows("roof.txt");
  await js("document.querySelector('[data-row-id=\"b\"]').click()");
  await shows("Words of b");
  expect(await typed()).toBe("");
  await press("o", NEW_THREAD);
  await at("/chat/new");
  await refilled();
  await shows("roof.txt");
}, 120_000);

test("a refused message is in the next new thread after its window is closed on it", async () => {
  refusing = true;
  await visit("/");
  await until("the composer", "!!document.querySelector('main textarea')");
  await send("Mend the roof");
  await at("/chat/new");
  await refilled();
  await visit("/chat/b");
  await shows("Words of b");
  await press("o", NEW_THREAD);
  await at("/chat/new");
  await refilled();
}, 120_000);

test("a message refused after leaving its thread waits there, file and all", async () => {
  await visit("/chat/a");
  await shows("Words of a");
  await attachFile();
  held = Promise.withResolvers();
  refusing = true;
  await send("Mend the roof");
  await waitFor("the send", async () => sent.length === 1, 5_000);
  expect(sent[0]?.attachment_ids).toEqual(["u1"]);
  await js("document.querySelector('[data-row-id=\"b\"]').click()");
  await shows("Words of b");
  held.resolve();
  await shows("No model answered.");
  expect(await typed()).toBe("");
  expect(await js<string>("document.body.innerText")).not.toContain("roof.txt");
  await js("history.back()");
  await shows("Words of a");
  await until(
    "the message back in the composer",
    `document.querySelector("main textarea").value === "Mend the roof"`,
  );
  await shows("roof.txt");
}, 120_000);

/** Starts a run in thread `a`, which stays in flight. */
async function startRun(): Promise<void> {
  await visit("/chat/a");
  await shows("Words of a");
  await send("Mend the roof");
  await until("the run", "!!document.querySelector('main [data-tone=stop]')");
}

test("Esc stops the run when nothing on the page has focus", async () => {
  await startRun();
  await js("document.activeElement.blur()");
  await press("Escape", "");
  await waitFor("the stop", async () => stops === 1, 5_000);
}, 120_000);

/** Starts a run, then presses Stop with a correction typed. The stop is still in flight when
 *  this returns; the result lets it through. */
async function stopWithCorrection(): Promise<() => void> {
  await startRun();
  const stopping = Promise.withResolvers<void>();
  held = stopping;
  await js(`(() => {
    const field = document.querySelector("main textarea");
    field.value = "Use slate";
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);
  await Bun.sleep(100);
  await js("document.querySelector('main [data-tone=stop]').click()");
  await waitFor("the stop", async () => stops === 1, 5_000);
  return () => {
    held = null;
    stopping.resolve();
  };
}

test("a correction typed with Stop is sent once the run has stopped", async () => {
  const stopped = await stopWithCorrection();
  expect(await typed()).toBe("");
  expect(sent).toHaveLength(1);
  stopped();
  await waitFor("the correction", async () => sent.length === 2, 5_000);
  expect(sent[1]).toMatchObject({ prompt: "Use slate", conversation_id: "a" });
  await shows("Use slate");
  await until("its run", "!!document.querySelector('main [data-tone=stop]')");
  await Bun.sleep(500);
  expect(await js<string>("document.querySelector('main').innerText")) //
    .toContain("Use slate");
  expect(
    await js<boolean>("!!document.querySelector('main [data-tone=stop]')"),
  ).toBe(true);
  expect(await typed()).toBe("");
}, 120_000);

test("a correction refused after Stop is back in the composer", async () => {
  const stopped = await stopWithCorrection();
  refusing = true;
  stopped();
  await shows("No model answered.");
  await until(
    "the correction back in the composer",
    `document.querySelector("main textarea").value === "Use slate"`,
  );
}, 120_000);

test("a correction typed with Stop goes back to its thread when the operator leaves first", async () => {
  const stopped = await stopWithCorrection();
  await js("document.querySelector('[data-row-id=\"b\"]').click()");
  await shows("Words of b");
  stopped();
  await Bun.sleep(300);
  expect(await typed()).toBe("");
  expect(sent).toHaveLength(1);
  await js("history.back()");
  await until(
    "the correction back in the composer",
    `document.querySelector("main textarea").value === "Use slate"`,
  );
}, 120_000);

test("⌘⌥↑ and ⌘⌥↓ step through the threads from any page", async () => {
  const down = () => press("ArrowDown", "metaKey: true, altKey: true");
  const up = () => press("ArrowUp", "metaKey: true, altKey: true");
  await visit("/calendar");
  await shows("Alpha");
  await down();
  await at("/chat/a");
  await shows("Words of a");
  await down();
  await at("/chat/b");
  await shows("Words of b");
  await js("history.go(-2)");
  await at("/calendar");
  await up();
  await at("/chat/a");
}, 120_000);

test("New while a first message is out opens a second thread the first can't take over", async () => {
  await visit("/chat/new");
  await until("the composer", "!!document.querySelector('main textarea')");
  held = Promise.withResolvers();
  await send("First");
  await waitFor("the send", async () => sent.length === 1, 5_000);
  await press("o", NEW_THREAD);
  await until("a second entry", "history.state.visit !== null");
  await until(
    "an empty room",
    `!document.querySelector("main").innerText.includes("First")`,
  );
  held.resolve();
  await until(
    "the first thread's row",
    "!!document.querySelector('[data-row-id=\"made\"]')",
  );
  expect(await js<string>("location.pathname")).toBe("/chat/new");
  await titled("New thread");
}, 120_000);

test("a new private thread is still private after a reload and under settings", async () => {
  await visit("/chat/a");
  await shows("Words of a");
  await js(
    `[...document.querySelectorAll("button")].find((b) => /new private/i.test(b.getAttribute("aria-label") ?? "")).click()`,
  );
  await at("/chat/new");
  await until("the private state", "history.state.private === true");
  await reload();
  await js(
    `document.dispatchEvent(new KeyboardEvent("keydown", { key: "?", code: "", shiftKey: true, bubbles: true }))`,
  );
  await until("settings", "location.search.includes('settings')");
  await js("history.back()");
  await until("settings closed", "!location.search.includes('settings')");
  await send("Secret");
  await waitFor("the send", async () => sent.length === 1, 5_000);
  expect(sent[0]?.private).toBe(true);
}, 120_000);

test("an id nothing answers says so and offers a new thread", async () => {
  await visit("/chat/nope");
  await shows("Thread not found");
  await titled("Thread not found");
  await js(
    `[...document.querySelectorAll("main button")].find((b) => b.textContent.trim() === "New thread").click()`,
  );
  await at("/chat/new");
}, 120_000);

test("a private thread behind a shut area shows a way in and nothing of itself", async () => {
  unlocked = false;
  await visit("/chat/p");
  await until("the PIN prompt", "!!document.querySelector('[role=dialog]')");
  await titled("Private thread");
  await js(
    `[...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "Cancel").click()`,
  );
  await until(
    "the unlock button",
    `[...document.querySelectorAll("main button")].some((b) => b.textContent.trim() === "Unlock")`,
  );
  expect(await js<string>("document.body.innerText")).not.toContain("Diary");
  unlocked = true;
  await js(
    `[...document.querySelectorAll("main button")].find((b) => b.textContent.trim() === "Unlock").click()`,
  );
  await shows("Words of p");
  await titled("Private thread");
}, 120_000);

test("typing for a private thread stays off disk, and a lock clears it from the page", async () => {
  await visit("/chat/a");
  await shows("Words of a");
  await js(
    `localStorage.setItem("heph.draft.chat:new:private:old", "older secret")`,
  );
  await reload();
  expect(await js<string>("JSON.stringify({ ...localStorage })")) //
    .not.toContain("older secret");
  await until(
    "the private section",
    `[...document.querySelectorAll("button")].some((b) => /new private/i.test(b.getAttribute("aria-label") ?? ""))`,
  );
  await js(
    `[...document.querySelectorAll("button")].find((b) => /new private/i.test(b.getAttribute("aria-label") ?? "")).click()`,
  );
  await at("/chat/new");
  await until("the private state", "history.state.private === true");
  await js(`(() => {
    const field = document.querySelector("main textarea");
    field.value = "dear diary";
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);
  await Bun.sleep(200);
  const kept = "JSON.stringify([{ ...localStorage }, history.state])";
  expect(await js<string>(kept)).not.toContain("dear diary");

  await js(
    `[...document.querySelectorAll("button")].find((b) => /lock private/i.test(b.getAttribute("aria-label") ?? "")).click()`,
  );
  const unlock = `[...document.querySelectorAll("main button")].find((b) => b.textContent.trim() === "Unlock")`;
  await until("the locked page", `!!${unlock}`);
  expect(
    await js<boolean>(
      `document.documentElement.outerHTML.includes("dear diary") || [...document.querySelectorAll("textarea, input")].some((f) => f.value.includes("dear diary"))`,
    ),
  ).toBe(false);
  expect(await js<string>(kept)).not.toContain("dear diary");

  // Open again as far as the backend goes, so Unlock needs no PIN here.
  unlocked = true;
  await js(`${unlock}.click()`);
  await until(
    "the text back",
    `document.querySelector("main textarea")?.value === "dear diary"`,
  );

  // A reload may lose the text, but not the lock.
  unlocked = false;
  await js("location.reload()");
  await until("the locked page after a reload", `!!${unlock}`);
  expect(await js<boolean>("!document.querySelector('main textarea')")).toBe(
    true,
  );
}, 120_000);
