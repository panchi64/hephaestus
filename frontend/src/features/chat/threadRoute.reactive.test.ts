import { afterAll, afterEach, beforeEach, expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { loadDraft, saveDraft } from "~/ui/components/composer/composerDraft";
import { stagedPrivate } from "~/features/private";
import { applyStatus, pinRequest, settlePin } from "~/features/private/store";
import {
  setStagedProjectId,
  stagedProjectId,
} from "~/lib/stores/stagedProject";
import { pluginWindows } from "~/lib/stores/pluginWindows";
import { threadTitle } from "~/lib/stores/threadTitle";
import { refreshSessions } from "./data/sessions";
import { mainChat } from "./mainChat";
import {
  closeThread,
  newThread,
  openThread,
  openThreadId,
  type ThreadNavigator,
} from "./threadNavigation";
import {
  provideComposer,
  returnDraft,
  takeReturnedFiles,
} from "./returnedDrafts";
import { rememberScroll } from "./scrollMemory";
import { followThreadRoute } from "./useThreadRoute";

/* The real controller, stream and route over a fake backend and a fake history. */

interface Thread {
  id: string;
  title: string | null;
  private?: boolean;
  /** Left out of the list, as a thread outside the project scope is. */
  unlisted?: boolean;
}

interface Run {
  say: (event: Record<string, unknown>) => void;
  end: () => void;
}

const real = {
  fetch: globalThis.fetch,
  document: globalThis.document,
  window: globalThis.window,
  localStorage: globalThis.localStorage,
};

let threads: Thread[] = [];
let unlocked = true;
let sent: Record<string, unknown>[] = [];
let detailReads: string[] = [];
let listFails = false;
let runs: Map<string, Run>;
/** Held `POST /chat` answers, when a test wants the operator to act first. */
let holdSend: Promise<void> | null = null;
let refuseSend = false;

/** Holds the answers to sends and queued edits until the returned call. */
function holdAnswers(): () => void {
  let answer = (): void => {};
  holdSend = new Promise((resolve) => (answer = resolve));
  return () => {
    holdSend = null;
    answer();
  };
}
let created = 0;
const stored = new Map<string, string>();

const json = (body: unknown, status = 200): Response =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

const row = (t: Thread) => ({
  id: t.id,
  title: t.title,
  created_at: "2026-12-22T10:00:00Z",
  updated_at: "2026-12-22T10:00:00Z",
  message_count: 1,
  preview: null,
  model: null,
  private: t.private ?? false,
});

function events(runId: string): Response {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      let seq = 0;
      const say: Run["say"] = (event) => {
        const frame = JSON.stringify({ ...event, seq: ++seq, ts: "" });
        controller.enqueue(new TextEncoder().encode(`data: ${frame}\n\n`));
      };
      runs.set(runId, {
        say,
        end: () => {
          say({ type: "run.ended", outcome: "done" });
          controller.close();
        },
      });
    },
  });
  return new Response(stream);
}

async function backend(url: string, init?: RequestInit): Promise<Response> {
  const path = new URL(url).pathname;
  if (path === "/chat" && init?.method === "POST") {
    const body = JSON.parse(String(init.body)) as Record<string, unknown>;
    sent.push(body);
    const refused = refuseSend;
    if (holdSend) await holdSend;
    if (refused) return json({ detail: "no model" }, 503);
    const id = (body.conversation_id as string | undefined) ?? `t${++created}`;
    if (!threads.some((t) => t.id === id))
      threads = [
        { id, title: null, private: body.private === true },
        ...threads,
      ];
    return json({ conversation_id: id, run_id: `run-${id}` });
  }
  if (init?.method === "PATCH" && path.includes("/inbox/")) {
    if (holdSend) await holdSend;
    return json({ detail: "already delivered" }, 404);
  }
  if (path === "/conversations")
    return listFails
      ? json({ detail: "boom" }, 500)
      : json(
          threads
            .filter((t) => !t.unlisted && (unlocked || !t.private))
            .map(row),
        );
  if (path === "/private/status")
    return json({
      pin_set: true,
      unlocked,
      relock_at: null,
      relock_minutes: 15,
    });
  const run = /^\/runs\/([^/]+)\/events$/.exec(path);
  if (run) return events(run[1]!);
  const detail = /^\/conversations\/([^/]+)$/.exec(path);
  if (detail) {
    const id = detail[1]!;
    detailReads.push(id);
    const thread = threads.find((t) => t.id === id);
    if (!thread) return json({ detail: "conversation not found" }, 404);
    if (thread.private && !unlocked)
      return json({ detail: "private_locked" }, 403);
    return json({
      ...row(thread),
      messages: [],
      context: null,
      permission_level: "auto",
    });
  }
  return json(path.endsWith("/title") ? { title: null } : []);
}

/** Requests answer over a few turns of the event loop, each followed by a flush. */
async function settle(): Promise<void> {
  for (let i = 0; i < 12; i++) {
    await new Promise((r) => setTimeout(r, 0));
    flush();
  }
}

function openAt(path: string) {
  let entries: { path: string; state?: unknown }[] = [{ path }];
  let index = 0;
  const [at, setAt] = createSignal(entries[0]!);
  const move = (by: number): void => {
    index = Math.min(entries.length - 1, Math.max(0, index + by));
    setAt(entries[index]!);
  };
  const go: ThreadNavigator["go"] = (to, options) => {
    const entry = { path: to, state: options?.state };
    const here = entries[index]!;
    if (to === here.path && entry.state === here.state) return;
    if (options?.replace) entries[index] = entry;
    else {
      entries = [...entries.slice(0, index + 1), entry];
      index++;
    }
    setAt(entry);
  };
  const close = createRoot((dispose) => {
    followThreadRoute({
      pathname: () => at().path,
      state: () => at().state,
      go,
    });
    return dispose;
  });
  return {
    go,
    back: () => move(-1),
    forward: () => move(1),
    path: () => entries[index]!.path,
    entries: () => entries.map((entry) => entry.path),
    states: () => JSON.stringify(entries),
    close,
  };
}

type Tab = ReturnType<typeof openAt>;
let tab: Tab | undefined;

async function visit(path: string): Promise<Tab> {
  tab = openAt(path);
  await settle();
  return tab;
}

/** Everything in localStorage, as one string to look for leaks in. */
const onDisk = (): string => JSON.stringify([...stored]);

/** What the backend answers, and the client hears, when the Private area opens or shuts. */
function setArea(
  open: boolean,
  by: { byOperator: boolean } = { byOperator: false },
): void {
  unlocked = open;
  applyStatus(
    { pin_set: true, unlocked: open, relock_at: null, relock_minutes: 15 },
    by,
  );
  refreshSessions();
}

beforeEach(async () => {
  stored.clear();
  const target = { addEventListener() {}, removeEventListener() {} };
  Object.assign(globalThis, {
    fetch: (url: string, init?: RequestInit) => backend(String(url), init),
    document: { ...target, visibilityState: "visible" },
    window: { ...target, innerWidth: 1200, innerHeight: 800 },
    localStorage: {
      getItem: (k: string) => stored.get(k) ?? null,
      setItem: (k: string, v: string) => stored.set(k, v),
      removeItem: (k: string) => stored.delete(k),
    },
  });
  threads = [
    { id: "a", title: "Alpha" },
    { id: "b", title: "Beta" },
  ];
  unlocked = true;
  sent = [];
  runs = new Map();
  listFails = false;
  holdSend = null;
  refuseSend = false;
  applyStatus({
    pin_set: true,
    unlocked: true,
    relock_at: null,
    relock_minutes: 15,
  });
  refreshSessions();
  await settle();
  detailReads = [];
});

// The controller outlives a page, so each test hands the next one an empty room.
afterEach(async () => {
  tab?.close();
  tab = undefined;
  settlePin(false);
  mainChat().seat(null);
  await settle();
});

afterAll(() => {
  Object.assign(globalThis, real);
});

test("a new thread straight after a load is new, and its message opens a new thread", async () => {
  const page = await visit("/calendar");
  newThread();
  await settle();
  expect(page.path()).toBe("/chat/new");
  expect(mainChat().currentId()).toBeNull();
  expect(detailReads).toEqual([]);
  void mainChat().stream.send("hello");
  await settle();
  expect(sent[0]?.conversation_id).toBeUndefined();
});

test("bare /chat takes the newest thread's URL without leaving itself in history", async () => {
  const page = await visit("/chat");
  expect(page.entries()).toEqual(["/chat/a"]);
  expect(mainChat().currentId()).toBe("a");
  expect(threadTitle()).toBe("Alpha");
});

test("a first turn puts its id in the URL while it streams, and reads no history", async () => {
  const page = await visit("/");
  newThread({ projectId: "p1" });
  await settle();
  const chat = mainChat();
  chat.setPermission("plan");
  chat.setEffort("high");
  chat.setAgentChoice("reviewer");
  saveDraft("chat:new", "typed meanwhile");
  void chat.stream.send("go");
  await settle();

  const id = chat.currentId()!;
  expect(id).toMatch(/^t\d+$/);
  expect(page.entries()).toEqual(["/", `/chat/${id}`]);
  expect(sent[0]).toMatchObject({ project_id: "p1", agent: "reviewer" });
  expect(chat.stream.sending()).toBe(true);
  expect(chat.stream.messages.map((m) => m.role)).toEqual([
    "user",
    "assistant",
  ]);
  expect(detailReads).toEqual([]);
  expect(chat.permission()).toBe("plan");
  expect(chat.permissionPending()).toBe(false);
  expect(chat.effort()).toBe("high");
  expect(chat.agentChoice()).toBe("reviewer");
  expect(loadDraft(`chat:${id}`)).toBe("typed meanwhile");
  expect(loadDraft("chat:new")).toBe("");

  runs.get(`run-${id}`)!.end();
  await settle();
  expect(chat.stream.sending()).toBe(false);
  expect(chat.currentId()).toBe(id);
  expect(chat.history()).toBe("ready");
});

test("leaving before the id arrives stays left, and the run keeps streaming", async () => {
  const page = await visit("/chat/new");
  let answer = (): void => {};
  holdSend = new Promise((resolve) => (answer = resolve));
  void mainChat().stream.send("go");
  await settle();
  page.go("/calendar");
  await settle();
  answer();
  await settle();
  expect(page.path()).toBe("/calendar");
  const id = mainChat().currentId();
  expect(id).not.toBeNull();
  expect(mainChat().stream.sending()).toBe(true);

  // The entry it was sent from is that thread, though the URL was never rewritten.
  page.back();
  await settle();
  expect(page.path()).toBe(`/chat/${id}`);
  expect(mainChat().stream.sending()).toBe(true);
  expect(mainChat().stream.messages.length).toBe(2);
});

test("opening another thread before the id arrives stays on that one", async () => {
  const page = await visit("/chat/new");
  let answer = (): void => {};
  holdSend = new Promise((resolve) => (answer = resolve));
  void mainChat().stream.send("go");
  await settle();
  openThread("a");
  await settle();
  answer();
  await settle();
  expect(page.path()).toBe("/chat/a");
  expect(mainChat().currentId()).toBe("a");
  expect(mainChat().stream.conversationId()).toBe("a");
});

test("a new thread asked for during another's first turn is a new one", async () => {
  const page = await visit("/chat/new");
  void mainChat().stream.send("first");
  await settle();
  const first = mainChat().currentId();
  newThread();
  await settle();
  expect(page.entries()).toEqual([`/chat/${first}`, "/chat/new"]);
  expect(mainChat().currentId()).toBeNull();
  expect(mainChat().stream.messages.length).toBe(0);
  expect(mainChat().stream.sending()).toBe(false);
});

test("a message handed over from another page is sent once, and not on a return", async () => {
  const page = await visit("/chat/a");
  page.go("/");
  await settle();
  newThread({
    message: {
      text: "from home",
      model: null,
      attachmentIds: ["u1"],
      command: { name: "reviewer", argument: "" },
      permissionLevel: "plan",
    },
  });
  await settle();
  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({
    prompt: "from home",
    attachment_ids: ["u1"],
    command: { name: "reviewer" },
    permission_level: "plan",
  });
  expect(sent[0]?.conversation_id).toBeUndefined();
  page.go("/chat/new");
  await settle();
  page.close();
  await visit("/chat/new");
  expect(sent).toHaveLength(1);
});

test("text a plugin offers waits in the composer instead of being sent", async () => {
  await visit("/chat/a");
  newThread({ message: { text: "draft", model: null, unsent: true } });
  await settle();
  expect(sent).toEqual([]);
  expect(loadDraft(mainChat().draftKey())).toBe("draft");
});

test("what a new thread is staged with leaves with it, and comes back with it", async () => {
  const page = await visit("/chat/a");
  newThread({ projectId: "p1", private: true });
  await settle();
  expect([stagedProjectId(), stagedPrivate()]).toEqual(["p1", true]);
  setStagedProjectId("p2");
  await settle();
  openThread("b");
  await settle();
  expect([stagedProjectId(), stagedPrivate()]).toEqual([undefined, false]);
  page.back();
  await settle();
  expect([stagedProjectId(), stagedPrivate()]).toEqual(["p2", true]);
});

test("a private thread left before its answer files itself private and nothing after it", async () => {
  const page = await visit("/chat/a");
  newThread({ projectId: "p1", private: true });
  await settle();
  const answer = holdAnswers();
  void mainChat().stream.send("secret");
  await settle();
  page.go("/chat/b");
  await settle();
  answer();
  await settle();
  expect(sent[0]).toMatchObject({ private: true, project_id: "p1" });
  page.go("/chat/new");
  await settle();
  void mainChat().stream.send("ordinary");
  await settle();
  expect(sent[1]?.private).toBeUndefined();
  expect(sent[1]?.project_id).toBeUndefined();
});

test("a private thread left for Home before its answer is still known as private", async () => {
  const page = await visit("/chat/a");
  newThread({ private: true });
  await settle();
  const answer = holdAnswers();
  void mainChat().stream.send("secret");
  await settle();
  page.go("/");
  await settle();
  expect(stagedPrivate()).toBe(false);
  answer();
  await settle();
  expect(mainChat().currentId()).not.toBeNull();
  expect(mainChat().privateId()).toBe(mainChat().currentId());
});

test("opening settings over a private new thread keeps it private", async () => {
  const page = await visit("/chat/a");
  newThread({ projectId: "p1", private: true });
  await settle();
  // The dialog pushes an entry of its own, which holds no visit.
  page.go("/chat/new", { state: undefined });
  await settle();
  void mainChat().stream.send("secret");
  await settle();
  expect(sent[0]).toMatchObject({ private: true, project_id: "p1" });
});

test("New on a staged private thread is another thread, with its text left behind", async () => {
  const page = await visit("/chat/a");
  newThread({ private: true });
  await settle();
  const secret = mainChat().draftKey();
  newThread();
  await settle();
  expect(page.entries()).toEqual(["/chat/a", "/chat/new", "/chat/new"]);
  expect(mainChat().draftKey()).not.toBe(secret);
  expect(stagedPrivate()).toBe(false);
});

test("New on an untouched new thread stays on it and takes the project", async () => {
  const page = await visit("/chat/a");
  newThread();
  await settle();
  newThread({ projectId: "p1" });
  await settle();
  expect(page.entries()).toEqual(["/chat/a", "/chat/new"]);
  expect(stagedProjectId()).toBe("p1");
});

test("New while the first message is still out opens a second thread, which the first leaves alone", async () => {
  const page = await visit("/chat/a");
  newThread({ projectId: "p1" });
  await settle();
  const answer = holdAnswers();
  mainChat().setPermission("plan");
  void mainChat().stream.send("first");
  await settle();
  newThread();
  await settle();
  expect(page.entries()).toEqual(["/chat/a", "/chat/new", "/chat/new"]);
  expect(mainChat().stream.messages.length).toBe(0);
  expect(mainChat().stream.sending()).toBe(false);
  expect(mainChat().permission()).not.toBe("plan");

  answer();
  await settle();
  expect(page.path()).toBe("/chat/new");
  expect(mainChat().currentId()).toBeNull();
  expect(threadTitle()).toBe("New thread");
  expect(threads).toHaveLength(3);

  void mainChat().stream.send("second");
  await settle();
  expect(sent[1]?.conversation_id).toBeUndefined();
  expect(sent[1]?.project_id).toBeUndefined();
  expect(threads).toHaveLength(4);
  expect(page.path()).toBe(`/chat/${threads[0]!.id}`);
});

test("a queued edit refused after leaving its thread waits in that thread's draft", async () => {
  await visit("/chat/a");
  const answer = holdAnswers();
  void mainChat().stream.editQueued("q1", "revised");
  await settle();
  openThread("b");
  await settle();
  answer();
  await settle();
  expect(loadDraft("chat:a")).toBe("revised");
  expect(loadDraft("chat:b")).toBe("");
  expect(mainChat().stream.undeliveredDraft()).toBeNull();
});

test("a refused message handed over from Home returns to its own thread, files and all", async () => {
  const page = await visit("/");
  const answer = holdAnswers();
  refuseSend = true;
  const file = {
    id: "u1",
    name: "a.txt",
    status: "ready",
    kbExcluded: false,
  } as const;
  newThread({
    message: {
      text: "from home",
      model: null,
      attachmentIds: ["u1"],
      attachments: [file],
    },
  });
  await settle();
  const from = mainChat().draftKey();
  newThread();
  await settle();
  const received: string[] = [];
  const release = provideComposer({
    key: mainChat().draftKey,
    receive: (text) => received.push(text),
  });
  answer();
  await settle();
  expect(received).toEqual([]);
  expect(loadDraft(mainChat().draftKey())).toBe("");
  expect(loadDraft(from)).toBe("from home");
  page.back();
  await settle();
  expect(mainChat().draftKey()).toBe(from);
  expect(takeReturnedFiles(from)).toEqual([file]);
  release();
});

test("an unknown id is missing, and picking a real thread recovers", async () => {
  const page = await visit("/chat/nope");
  expect(mainChat().history()).toBe("missing");
  expect(threadTitle()).toBe("Thread not found");
  openThread("a");
  await settle();
  expect(page.path()).toBe("/chat/a");
  expect(threadTitle()).toBe("Alpha");
});

test("picking the open thread again reads it again", async () => {
  await visit("/chat/a");
  expect(detailReads).toEqual(["a"]);
  openThread("a");
  await settle();
  expect(detailReads).toEqual(["a", "a"]);
});

test("a private thread behind a shut area says only that, and opens on the PIN", async () => {
  threads = [{ id: "p", title: "Diary", private: true }, ...threads];
  unlocked = false;
  applyStatus({
    pin_set: true,
    unlocked: false,
    relock_at: null,
    relock_minutes: 15,
  });
  refreshSessions();
  await settle();
  await visit("/chat/p");
  expect(pinRequest()?.mode).toBe("unlock");
  expect(threadTitle()).toBe("Private thread");
  settlePin(false);
  await settle();
  expect(threadTitle()).toBe("Private thread");
  expect(mainChat().currentId()).toBeNull();
  expect(pinRequest()).toBeNull();

  unlocked = true;
  applyStatus({
    pin_set: true,
    unlocked: true,
    relock_at: null,
    relock_minutes: 15,
  });
  refreshSessions();
  await settle();
  expect(mainChat().currentId()).toBe("p");
  expect(mainChat().history()).toBe("ready");
  expect(mainChat().title()).toBe("Diary");
  expect(threadTitle()).toBe("Private thread");
});

test("an area that relocks takes the open thread off screen and offers it back", async () => {
  threads = [{ id: "p", title: "Diary", private: true }, ...threads];
  refreshSessions();
  const page = await visit("/chat/p");
  expect(mainChat().title()).toBe("Diary");
  unlocked = false;
  const shut = {
    pin_set: true,
    unlocked: false,
    relock_at: null,
    relock_minutes: 15,
  };
  applyStatus(shut);
  await settle();
  expect(page.path()).toBe("/chat/p");
  expect(mainChat().currentId()).toBeNull();
  expect(threadTitle()).toBe("Private thread");
  expect(pinRequest()?.mode).toBe("unlock");
});

test("a lock the operator asked for prompts for nothing", async () => {
  threads = [{ id: "p", title: "Diary", private: true }, ...threads];
  refreshSessions();
  await visit("/chat/p");
  unlocked = false;
  applyStatus(
    { pin_set: true, unlocked: false, relock_at: null, relock_minutes: 15 },
    { byOperator: true },
  );
  await settle();
  expect(threadTitle()).toBe("Private thread");
  expect(pinRequest()).toBeNull();
});

for (const byOperator of [true, false])
  test(`a staged private thread is shut away by ${byOperator ? "a lock the operator asked for" : "the timed relock"}, and comes back whole`, async () => {
    const page = await visit("/chat/a");
    newThread({ projectId: "p1", private: true });
    await settle();
    const chat = mainChat();
    const draft = chat.draftKey();
    saveDraft(draft, "dear diary");
    chat.setPermission("plan");
    setArea(false, { byOperator });
    await settle();
    expect(threadTitle()).toBe("Private thread");
    expect(chat.currentId()).toBeNull();
    expect(pinRequest()?.mode).toBe(byOperator ? undefined : "unlock");
    expect(page.path()).toBe("/chat/new");

    setArea(true);
    await settle();
    expect(threadTitle()).toBe("New thread");
    expect(chat.draftKey()).toBe(draft);
    expect(loadDraft(draft)).toBe("dear diary");
    expect([stagedProjectId(), stagedPrivate()]).toEqual(["p1", true]);
    expect(chat.permission()).toBe("plan");
    saveDraft(draft, "");
  });

test("Back into a staged private thread after the lock asks for the PIN", async () => {
  const page = await visit("/chat/a");
  newThread({ private: true });
  await settle();
  openThread("b");
  await settle();
  setArea(false, { byOperator: true });
  await settle();
  expect(threadTitle()).toBe("Beta");
  page.back();
  await settle();
  expect(threadTitle()).toBe("Private thread");
  setArea(true);
  await settle();
  expect(threadTitle()).toBe("New thread");
  expect(stagedPrivate()).toBe(true);
});

test("a private first message accepted after the lock leaves its thread locked at its own URL", async () => {
  const page = await visit("/chat/a");
  newThread({ private: true });
  await settle();
  const answer = holdAnswers();
  void mainChat().stream.send("secret");
  await settle();
  setArea(false, { byOperator: true });
  await settle();
  answer();
  await settle();
  expect(page.path()).toBe(`/chat/${threads[0]!.id}`);
  expect(threadTitle()).toBe("Private thread");
  expect(mainChat().currentId()).toBeNull();
});

test("nothing typed for a private thread reaches localStorage or the history entry", async () => {
  const page = await visit("/chat/a");
  newThread({ private: true });
  await settle();
  const chat = mainChat();
  const staged = chat.draftKey();
  saveDraft(staged, "secret typed");
  expect(onDisk()).not.toContain("secret");

  // Refused, and returned to the draft.
  refuseSend = true;
  expect(await chat.stream.send("secret refused")).toBe(false);
  returnDraft(staged, "secret refused");
  expect(loadDraft(staged)).toBe("secret refused\nsecret typed");
  expect(onDisk()).not.toContain("secret");

  // Accepted: the draft moves to the thread's own key.
  refuseSend = false;
  void chat.stream.send("secret sent");
  await settle();
  const id = chat.currentId()!;
  expect(loadDraft(`chat:${id}`)).toContain("secret typed");
  expect(onDisk()).not.toContain("secret");

  // A queued edit refused once the thread was left, and a lock.
  const answer = holdAnswers();
  void chat.stream.editQueued("q1", "secret edit");
  openThread("a");
  await settle();
  answer();
  await settle();
  expect(loadDraft(`chat:${id}`)).toContain("secret edit");
  setArea(false);
  await settle();
  saveDraft(`chat:${id}`, "secret after the lock");
  expect(onDisk()).not.toContain("secret");
  expect(page.states()).not.toContain("secret");
  saveDraft(`chat:${id}`, "");
});

test("a draft follows its thread into the Private area and out again", async () => {
  await visit("/chat/a");
  saveDraft("chat:a", "about the roof");
  expect(onDisk()).toContain("about the roof");
  const file = async (filed: boolean) => {
    threads = threads.map((t) => (t.id === "a" ? { ...t, private: filed } : t));
    refreshSessions();
    await settle();
  };
  await file(true);
  expect(onDisk()).not.toContain("about the roof");
  expect(loadDraft("chat:a")).toBe("about the roof");
  await file(false);
  expect(onDisk()).toContain("about the roof");
});

test("a private thread's draft from an earlier build is taken off disk once it is listed", async () => {
  await visit("/chat/a");
  stored.set("heph.draft.chat:old", "old secret");
  stored.set("heph.draft.agent:old", "old aside");
  threads = [{ id: "old", title: "Old", private: true }, ...threads];
  refreshSessions();
  await settle();
  expect(onDisk()).not.toContain("old secret");
  expect(onDisk()).not.toContain("old aside");
  expect(loadDraft("chat:old")).toBe("old secret");
});

test("an unlisted thread is filed by its own read", async () => {
  threads = [
    { id: "x", title: "Out of scope", unlisted: true },
    { id: "q", title: "Hidden diary", private: true, unlisted: true },
    ...threads,
  ];
  stored.set("heph.draft.chat:x", "kept words");
  await visit("/chat/x");
  expect(threadTitle()).toBe("Out of scope");
  expect(loadDraft("chat:x")).toBe("kept words");
  saveDraft("chat:x", "more words");
  expect(onDisk()).toContain("more words");

  stored.set("heph.draft.chat:q", "old secret");
  openThread("q");
  await settle();
  expect(threadTitle()).toBe("Private thread");
  expect(onDisk()).not.toContain("old secret");
  setArea(false, { byOperator: true });
  await settle();
  expect(mainChat().currentId()).toBeNull();
  expect(threadTitle()).toBe("Private thread");
});

test("a plugin window a private thread's run opens is marked untold, an ordinary one isn't", async () => {
  threads = [{ id: "p", title: "Diary", private: true }, ...threads];
  refreshSessions();
  for (const [id, untold] of [
    ["p", true],
    ["a", false],
  ] as const) {
    tab?.close();
    await visit(`/chat/${id}`);
    void mainChat().stream.send("open it");
    await settle();
    runs.get(`run-${id}`)!.say({
      type: "plugin.window_open",
      conversation_id: id,
      plugin_id: `plugin-${id}`,
      plugin: "snake",
      window: "main",
      title: "Snake",
      width: 300,
      height: 300,
      min_width: 200,
      min_height: 200,
      resizable: true,
    });
    await settle();
    const opened = pluginWindows().find((w) => w.pluginId === `plugin-${id}`);
    expect(opened?.untold).toBe(untold);
  }
});

test("moving a thread into the Private area drops the stored scroll positions", async () => {
  await visit("/chat/a");
  rememberScroll("s1:s1::diary/may.md", 10, true);
  threads = threads.map((t) => (t.id === "a" ? { ...t, private: true } : t));
  refreshSessions();
  await settle();
  expect(onDisk()).not.toContain("diary");
});

test("text typed before a thread is known to be private or not waits in memory", async () => {
  threads = [{ id: "u", title: "Unsure" }, ...threads];
  listFails = true;
  tab = openAt("/chat/u");
  flush();
  // Neither the list nor the thread's own read has answered.
  expect(mainChat().filing()).toBe("unknown");
  saveDraft("chat:u", "typed early");
  expect(onDisk()).not.toContain("typed early");
  await settle();
  expect(onDisk()).toContain("typed early");
});

test("Back and Forward step through threads", async () => {
  const page = await visit("/chat/a");
  openThread("b");
  await settle();
  newThread();
  await settle();
  page.back();
  await settle();
  expect(mainChat().currentId()).toBe("b");
  page.back();
  await settle();
  expect(mainChat().currentId()).toBe("a");
  page.forward();
  await settle();
  expect(mainChat().currentId()).toBe("b");
  expect(threadTitle()).toBe("Beta");
});

test("a renamed thread renames the tab", async () => {
  await visit("/chat/a");
  threads = [{ id: "a", title: "Renamed" }];
  refreshSessions();
  await settle();
  expect(threadTitle()).toBe("Renamed");
});

test("deleting the open thread leaves its URL, and deleting another changes nothing", async () => {
  const page = await visit("/chat/a");
  closeThread("b");
  await settle();
  expect(page.path()).toBe("/chat/a");
  closeThread("a");
  await settle();
  expect(page.entries()).toEqual(["/chat/new"]);
});

test("deleting the room's thread from another page empties the room and stays there", async () => {
  const page = await visit("/chat/a");
  page.go("/calendar");
  await settle();
  expect(openThreadId()).toBe("a");
  closeThread("a");
  await settle();
  expect(page.path()).toBe("/calendar");
  expect(mainChat().currentId()).toBeNull();
});
