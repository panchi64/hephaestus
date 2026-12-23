import { afterAll, afterEach, beforeEach, expect, spyOn, test } from "bun:test";
import { createRoot, createSignal, flush, onCleanup } from "solid-js";
import { toast } from "~/ui";
import { loadDraft, saveDraft } from "~/ui/components/composer/composerDraft";
import { stagedPrivate, withPrivateAccess } from "~/features/private";
import {
  applyStatus,
  markLocked,
  pinRequest,
  settlePin,
} from "~/features/private/store";
import {
  activeProjectId,
  setActiveProject,
  setUnscoped,
} from "~/lib/stores/projects";
import {
  setStagedProjectId,
  stagedProjectId,
} from "~/lib/stores/stagedProject";
import { pluginWindows } from "~/lib/stores/pluginWindows";
import { threadTitle } from "~/lib/stores/threadTitle";
import { clearData } from "~/features/settings/data";
import { deleteConversation } from "./data/conversations";
import { refreshSessions, useChatSessions } from "./data/sessions";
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
import { createRoomAttachments } from "./roomAttachments";
import { rememberScroll } from "./scrollMemory";
import { followThreadRoute } from "./useThreadRoute";
import { roomThread, threadToast } from "./whileShown";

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
  /** Closes the stream with the run still going. */
  cut: () => void;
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
let detailFails = false;
/** Holds a thread's own read. */
let holdDetail: Promise<void> | null = null;
let statusFails = false;
let runs: Map<string, Run>;
/** Held `POST /chat` answers, when a test wants the operator to act first. */
let holdSend: Promise<void> | null = null;
let refuseSend = false;
let refuseModel = false;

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
/** On the window or the document. */
let listeners: { type: string; heard: () => void }[] = [];
let filingChecks: string[] = [];
let streamReads: string[] = [];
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
        cut: () => controller.close(),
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
  if (path === "/data/clear/chats") {
    const skipped = threads.filter((t) => t.id === "busy");
    const deleted = threads.length - skipped.length;
    threads = skipped;
    return json({ deleted, skipped_ids: skipped.map((t) => t.id) });
  }
  const activated = /^\/projects\/([^/]+)\/activate$/.exec(path)?.[1];
  if (activated || path === "/projects/deactivate")
    return json({
      projects: activated ? [{ id: activated }] : [],
      activeId: activated ?? null,
    });
  if (path === "/models/roles/main" && refuseModel)
    return json({ detail: "e1 is disabled" }, 422);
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
  if (path === "/private/status" && statusFails)
    return json({ detail: "boom" }, 500);
  if (path === "/private/status")
    return json({
      pin_set: true,
      unlocked,
      relock_at: null,
      relock_minutes: 15,
    });
  const run = /^\/runs\/([^/]+)\/events$/.exec(path);
  if (run) {
    streamReads.push(run[1]!);
    const thread = threads.find((t) => `run-${t.id}` === run[1]);
    if (thread?.private && !unlocked)
      return json({ detail: "private_locked" }, 403);
    return events(run[1]!);
  }
  const detail = /^\/conversations\/([^/]+)$/.exec(path);
  if (detail && init?.method === "DELETE") {
    threads = threads.filter((t) => t.id !== detail[1]);
    return new Response(null, { status: 204 });
  }
  if (detail) {
    const id = detail[1]!;
    detailReads.push(id);
    if (holdDetail) await holdDetail;
    if (detailFails) return json({ detail: "boom" }, 500);
    const thread = threads.find((t) => t.id === id);
    if (!thread) return json({ detail: "This thread no longer exists." }, 404);
    if (thread.private && !unlocked)
      return json({ detail: "private_locked" }, 403);
    return json({
      ...row(thread),
      messages: [
        {
          id: `m-${id}`,
          role: "user",
          content: `Words of ${id}`,
          created_at: "2026-12-22T10:00:00Z",
        },
      ],
      context: null,
      permission_level: "auto",
    });
  }
  const tasksOf = /^\/conversations\/([^/]+)\/tasks$/.exec(path)?.[1];
  if (tasksOf) {
    filingChecks.push(tasksOf);
    if (detailFails) return json({ detail: "boom" }, 500);
    if (!threads.some((t) => t.id === tasksOf))
      return json({ detail: "This thread no longer exists." }, 404);
    if (!unlocked && threads.find((t) => t.id === tasksOf)?.private)
      return json({ detail: "private_locked" }, 403);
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
  takeReturnedFiles("chat:new");
  const target = {
    addEventListener: (type: string, heard: () => void) =>
      listeners.push({ type, heard }),
    removeEventListener: (type: string, heard: () => void) => {
      listeners = listeners.filter((l) => l.type !== type || l.heard !== heard);
    },
  };
  Object.assign(globalThis, {
    fetch: (url: string, init?: RequestInit) => backend(String(url), init),
    document: { ...target, visibilityState: "visible" },
    window: { ...target, innerWidth: 1200, innerHeight: 800 },
    localStorage: {
      getItem: (k: string) => stored.get(k) ?? null,
      setItem: (k: string, v: string) => stored.set(k, v),
      removeItem: (k: string) => stored.delete(k),
      key: (i: number) => [...stored.keys()][i] ?? null,
      get length() {
        return stored.size;
      },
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
  detailFails = false;
  holdDetail = null;
  statusFails = false;
  holdSend = null;
  refuseSend = false;
  refuseModel = false;
  applyStatus({
    pin_set: true,
    unlocked: true,
    relock_at: null,
    relock_minutes: 15,
  });
  setUnscoped(true);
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
  setUnscoped(true);
  await settle();
});

afterAll(() => {
  Object.assign(globalThis, real);
  Reflect.deleteProperty(navigator, "locks");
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

test("a level picked and not sent yet survives the thread being read again", async () => {
  await visit("/chat/a");
  const chat = mainChat();
  const stored = chat.permission();
  expect(chat.permissionPending()).toBe(false);
  const picked = stored === "plan" ? "auto" : "plan";
  chat.setPermission(picked);
  const reads = detailReads.length;
  chat.reloadHistory();
  await settle();
  expect(detailReads.length).toBeGreaterThan(reads);
  expect(chat.permission()).toBe(picked);

  openThread("b");
  await settle();
  openThread("a");
  await settle();
  expect(chat.permission()).toBe(stored);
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

for (const left of [false, true])
  test(`a thread started in a project the rail doesn't list brings it into the scope${left ? ", even left before the answer" : ""}`, async () => {
    await setActiveProject(null);
    await visit("/calendar");
    newThread({ projectId: "p7" });
    await settle();
    const answer = holdAnswers();
    void mainChat().stream.send("hello", []);
    await settle();
    expect(activeProjectId()).toBeNull();
    if (left) openThread("a");
    await settle();
    answer();
    await settle();
    expect(activeProjectId()).toBe("p7");
    for (const run of runs.values()) run.end();
    await settle();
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
      // Picking one reads the picker's store, which no effect may do untracked.
      model: { endpointId: "e1", model: "m1" },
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
  expect(mainChat().filing()).toBe("private");
});

test("a private thread created while the list can't be read is still filed and hidden", async () => {
  await visit("/chat/a");
  newThread({ private: true });
  await settle();
  listFails = true;
  void mainChat().stream.send("secret");
  await settle();
  expect(mainChat().summary()).toBeUndefined();
  expect(mainChat().filing()).toBe("private");
  setArea(false, { byOperator: true });
  await settle();
  expect(mainChat().currentId()).toBeNull();
  expect(mainChat().stream.messages).toHaveLength(0);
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

test("a correction sent with a Stop pressed before the id arrives stays on the one thread", async () => {
  const page = await visit("/chat/new");
  const chat = mainChat();
  const answer = holdAnswers();
  void chat.stream.send("first");
  await settle();
  const onThread = chat.holdSeat();
  void chat.stream.cancel().then(() => chat.stream.send("correction"));
  await settle();
  expect(sent).toHaveLength(1);
  answer();
  await settle();
  expect(onThread()).toBe(true);
  const id = threads[0]!.id;
  expect(threads).toHaveLength(3);
  expect(sent[1]?.conversation_id).toBe(id);
  expect(page.path()).toBe(`/chat/${id}`);
  expect(chat.currentId()).toBe(id);
  expect(chat.stream.conversationId()).toBe(id);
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

const FILE = {
  id: "u1",
  name: "a.txt",
  status: "ready",
  kbExcluded: false,
} as const;

/** Sends a message with a file, to be refused. Resolves the key it was sent from. */
async function refusedFromHome(
  filedPrivate = false,
  text = "from home",
): Promise<string> {
  refuseSend = true;
  newThread({
    private: filedPrivate,
    message: {
      text,
      model: null,
      attachmentIds: ["u1"],
      attachments: [FILE],
    },
  });
  await settle();
  return mainChat().draftKey();
}

test("a message from Home whose model can't be saved isn't sent, and comes back whole", async () => {
  await visit("/");
  const errors = spyOn(toast, "error");
  refuseModel = true;
  newThread({
    message: {
      text: "from home",
      model: { endpointId: "e1", model: "m1" },
      attachmentIds: ["u1"],
      attachments: [FILE],
    },
  });
  await settle();
  const draft = mainChat().draftKey();
  expect(sent).toEqual([]);
  expect(loadDraft(draft)).toBe("from home");
  expect(takeReturnedFiles(draft)).toEqual([FILE]);
  expect(mainChat().stream.messages).toHaveLength(0);
  expect(mainChat().stream.sending()).toBe(false);
  expect(errors.mock.calls.map(([text]) => text)).toEqual([
    "Couldn't switch the model. e1 is disabled",
  ]);
  errors.mockRestore();
});

test("a message from Home refused on its own thread stays there, and Back finds it again", async () => {
  const page = await visit("/");
  const from = await refusedFromHome();
  expect(from).not.toBe("chat:new");
  expect(loadDraft(from)).toBe("from home");
  openThread("b");
  await settle();
  expect(loadDraft(from)).toBe("");
  expect(loadDraft("chat:new")).toBe("from home");
  page.back();
  await settle();
  expect(mainChat().draftKey()).toBe(from);
  expect(loadDraft(from)).toBe("from home");
  expect(loadDraft("chat:new")).toBe("");
  expect(takeReturnedFiles(from)).toEqual([FILE]);
});

test("a message from Home refused and left is in the next new thread, files and all", async () => {
  const page = await visit("/");
  await refusedFromHome();
  page.go("/calendar");
  await settle();
  newThread();
  await settle();
  expect(mainChat().draftKey()).toBe("chat:new");
  expect(loadDraft("chat:new")).toBe("from home");
  expect(takeReturnedFiles("chat:new")).toEqual([FILE]);
});

/** The room with its composer up, whose text is the draft on screen. */
function openRoom() {
  return createRoot((close) => {
    const { draftKey } = mainChat();
    const room = createRoomAttachments(mainChat());
    onCleanup(
      provideComposer({
        key: draftKey,
        receive: (text, files) => {
          const now = loadDraft(draftKey());
          saveDraft(draftKey(), now ? `${now}\n${text}` : text);
          room.receive(files);
        },
      }),
    );
    return {
      close,
      files: () => room.attachments.items().map((file) => file.id),
      attach: (id: string) =>
        room.attachments.restore([
          ...room.attachments.snapshot(),
          { ...FILE, id },
        ]),
      /** The composer clears itself as it sends. */
      sendAll: () => {
        room.noteSend(room.attachments.snapshot(), true);
        room.attachments.clear();
        saveDraft(draftKey(), "");
      },
    };
  });
}

test("a refused message's files follow its text to the next New, and come back with Back", async () => {
  const page = await visit("/");
  const room = openRoom();
  const from = await refusedFromHome();
  expect(room.files()).toEqual(["u1"]);
  room.attach("u2");
  openThread("b");
  await settle();
  expect(room.files()).toEqual([]);
  for (let i = 0; i < 2; i++) {
    newThread();
    await settle();
    expect(loadDraft(mainChat().draftKey())).toBe("from home");
    expect(room.files()).toEqual(["u1", "u2"]);
    page.back();
    await settle();
    expect(room.files()).toEqual([]);
  }
  page.back();
  await settle();
  expect(mainChat().draftKey()).toBe(from);
  expect(loadDraft(from)).toBe("from home");
  expect(room.files()).toEqual(["u1", "u2"]);
  expect(loadDraft("chat:new")).toBe("");
  expect(takeReturnedFiles("chat:new")).toEqual([]);
  room.close();
});

test("a refused message's files outlast the room it was left from", async () => {
  const page = await visit("/");
  const first = openRoom();
  await refusedFromHome();
  page.go("/calendar");
  first.close();
  await settle();
  newThread();
  await settle();
  const room = openRoom();
  await settle();
  expect(loadDraft(mainChat().draftKey())).toBe("from home");
  expect(room.files()).toEqual(["u1"]);
  room.close();
});

test("files a refused message left behind don't come back once they are sent", async () => {
  const page = await visit("/");
  const room = openRoom();
  const from = await refusedFromHome(false, "");
  openThread("b");
  await settle();
  newThread();
  await settle();
  expect(room.files()).toEqual(["u1"]);
  room.sendAll();
  page.back();
  await settle();
  page.back();
  await settle();
  expect(mainChat().draftKey()).toBe(from);
  expect(room.files()).toEqual([]);
  room.close();
});

test("a file attached and never sent is dropped with its thread", async () => {
  await visit("/chat/a");
  const room = openRoom();
  newThread();
  await settle();
  room.attach("u3");
  await settle();
  openThread("b");
  await settle();
  newThread();
  await settle();
  expect(room.files()).toEqual([]);
  room.close();
});

/** Web Locks as this window sees them, with the names other open windows hold. */
function lockedElsewhere(...names: string[]): string[] {
  const asked: string[] = [];
  const request = (
    name: string,
    _options: unknown,
    granted?: (lock: object | null) => unknown,
  ): Promise<unknown> => {
    asked.push(name);
    if (granted)
      return Promise.resolve(granted(names.includes(name) ? null : {}));
    return new Promise(() => {});
  };
  Object.defineProperty(navigator, "locks", {
    configurable: true,
    value: { request },
  });
  return asked;
}

test("text a closed window left on its own thread opens in the next new one", async () => {
  lockedElsewhere("heph.draft.chat:new:open");
  stored.set("heph.draft.chat:new:gone", "left behind");
  stored.set("heph.draft.chat:new:open", "still being written");
  const page = await visit("/chat/new");
  newThread();
  await settle();
  expect(mainChat().draftKey()).toBe("chat:new:gone");
  expect(loadDraft("chat:new:gone")).toBe("left behind");
  openThread("b");
  await settle();
  newThread();
  await settle();
  expect(mainChat().draftKey()).toBe("chat:new");
  expect(loadDraft("chat:new")).toBe("left behind");
  expect(loadDraft("chat:new:open")).toBe("still being written");
  expect(page.path()).toBe("/chat/new");
});

test("text a closed window left is never offered to a private thread", async () => {
  lockedElsewhere();
  stored.set("heph.draft.chat:new:lost", "left behind");
  await visit("/chat/a");
  newThread({ private: true });
  await settle();
  expect(mainChat().draftKey()).not.toBe("chat:new:lost");
  expect(loadDraft(mainChat().draftKey())).toBe("");
  newThread();
  await settle();
  expect(mainChat().draftKey()).toBe("chat:new:lost");
});

test("a new thread's own draft is locked against other windows", async () => {
  const asked = lockedElsewhere();
  await visit("/");
  const from = await refusedFromHome();
  expect(asked).toEqual([`heph.draft.${from}`]);
});

test("without Web Locks another window's draft is left where it is", async () => {
  Reflect.deleteProperty(navigator, "locks");
  stored.set("heph.draft.chat:new:gone", "left behind");
  await visit("/chat/a");
  newThread();
  await settle();
  expect(mainChat().draftKey()).toBe("chat:new");
  expect(loadDraft("chat:new:gone")).toBe("left behind");
});

test("a message from Home refused after another new thread was opened comes to that one", async () => {
  await visit("/");
  const answer = holdAnswers();
  await refusedFromHome();
  newThread();
  await settle();
  const received: string[] = [];
  const release = provideComposer({
    key: mainChat().draftKey,
    receive: (text) => received.push(text),
  });
  answer();
  await settle();
  release();
  expect(received).toEqual(["from home"]);
});

test("a refused message left for a new thread with text in it is kept above that text", async () => {
  const page = await visit("/");
  saveDraft("chat:new", "half written");
  const from = await refusedFromHome();
  openThread("b");
  await settle();
  expect(loadDraft("chat:new")).toBe("from home\nhalf written");
  page.back();
  await settle();
  expect(loadDraft(from)).toBe("");
  expect(loadDraft("chat:new")).toBe("from home\nhalf written");
});

test("Back leaves a refused message where it went once it has been edited there", async () => {
  const page = await visit("/");
  const from = await refusedFromHome();
  openThread("b");
  await settle();
  saveDraft("chat:new", "from home, reworded");
  page.back();
  await settle();
  expect(loadDraft(from)).toBe("");
  expect(loadDraft("chat:new")).toBe("from home, reworded");
});

test("text typed after a message whose thread was left is kept once that message is accepted", async () => {
  await visit("/");
  const answer = holdAnswers();
  newThread({ message: { text: "from home", model: null } });
  await settle();
  saveDraft(mainChat().draftKey(), "and the gutters");
  openThread("b");
  await settle();
  answer();
  await settle();
  expect(mainChat().currentId()).toBe("b");
  expect(loadDraft("chat:new")).toBe("and the gutters");
});

test("a left thread's text stays out of the one still waiting on the shared draft", async () => {
  const page = await visit("/chat/a");
  newThread();
  await settle();
  const answer = holdAnswers();
  void mainChat().stream.send("first");
  await settle();
  newThread();
  await settle();
  saveDraft(mainChat().draftKey(), "for the second");
  page.back();
  await settle();
  expect(mainChat().draftKey()).toBe("chat:new");
  expect(loadDraft("chat:new")).toBe("");
  answer();
  await settle();
  expect(loadDraft("chat:new")).toBe("for the second");
});

test("a refused private message that is left stays off disk and out of ordinary threads", async () => {
  await visit("/");
  await refusedFromHome(true);
  openThread("b");
  await settle();
  expect(loadDraft("chat:new:private")).toBe("from home");
  expect(loadDraft("chat:new")).toBe("");
  expect(onDisk()).not.toContain("from home");
  saveDraft("chat:new:private", "");
});

test("text typed after a message from Home follows its thread, even accepted from another page", async () => {
  const page = await visit("/");
  const answer = holdAnswers();
  newThread({ message: { text: "from home", model: null } });
  await settle();
  saveDraft(mainChat().draftKey(), "and the gutters");
  page.go("/calendar");
  await settle();
  expect(loadDraft("chat:new")).toBe("");
  answer();
  await settle();
  expect(loadDraft(`chat:${mainChat().currentId()}`)).toBe("and the gutters");
  expect(loadDraft("chat:new")).toBe("");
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

/** The relock timer shutting the area with no backend to ask. */
function lockUnreachable(): void {
  detailFails = true;
  listFails = true;
  markLocked();
}

test("a private thread no list names is cleared when the area locks with the backend gone", async () => {
  threads = [
    { id: "q", title: "Hidden diary", private: true, unlisted: true },
    ...threads,
  ];
  const page = await visit("/chat/q");
  expect(mainChat().stream.messages).toHaveLength(1);
  lockUnreachable();
  await settle();
  expect(page.path()).toBe("/chat/q");
  expect(mainChat().currentId()).toBeNull();
  expect(mainChat().stream.messages).toHaveLength(0);
  expect(threadTitle()).toBe("Private thread");
  expect(pinRequest()?.mode).toBe("unlock");
});

test("a thread moved to Private after it was read is still cleared by the lock", async () => {
  await visit("/chat/a");
  threads = threads.map((t) => (t.id === "a" ? { ...t, private: true } : t));
  refreshSessions();
  await settle();
  lockUnreachable();
  await settle();
  expect(mainChat().currentId()).toBeNull();
  expect(mainChat().stream.messages).toHaveLength(0);
  expect(threadTitle()).toBe("Private thread");
});

test("a thread nothing has filed when the area locks is hidden, and shown once it is known", async () => {
  threads = [{ id: "v", title: "Vague", unlisted: true }, ...threads];
  detailFails = true;
  await visit("/chat/v");
  expect(mainChat().filing()).toBe("unknown");
  lockUnreachable();
  await settle();
  expect(mainChat().currentId()).toBeNull();
  expect(threadTitle()).toBe("Private thread");
  expect(pinRequest()?.mode).toBe("unlock");

  // The backend is back, and the list says the thread was ordinary all along.
  detailFails = false;
  listFails = false;
  threads = threads.map((t) => ({ ...t, unlisted: false }));
  refreshSessions();
  await settle();
  expect(mainChat().currentId()).toBe("v");
  expect(threadTitle()).toBe("Vague");
});

/** Thread `id`, which no list names, hidden by a lock that fell before anything filed it. */
async function hiddenUnfiled(id: string, filedPrivate = false): Promise<void> {
  threads = [
    { id, title: "Wander", unlisted: true, private: filedPrivate },
    ...threads,
  ];
  detailFails = true;
  await visit(`/chat/${id}`);
  unlocked = false;
  lockUnreachable();
  await settle();
  expect(mainChat().isShut(id)).toBe(true);
  expect(pinRequest()?.mode).toBe("unlock");
  settlePin(false);
}

const focusWindow = (): void => {
  for (const { type, heard } of listeners) if (type === "focus") heard();
};

test("a thread hidden only by the lock's timing opens when it is come back to", async () => {
  await hiddenUnfiled("w1");
  detailFails = false;
  openThread("a");
  await settle();
  openThread("w1");
  await settle();
  expect(mainChat().currentId()).toBe("w1");
  expect(threadTitle()).toBe("Wander");
});

for (const [ordinary, secret, how, ask] of [
  ["o1", "s1", "the window is focused", (_id: string) => focusWindow()],
  ["o2", "s2", "it is picked again", openThread],
] as const) {
  test(`a hidden thread that is ordinary is shown when ${how}`, async () => {
    await hiddenUnfiled(ordinary);
    ask(ordinary);
    await settle();
    // No answer yet.
    expect(threadTitle()).toBe("Private thread");
    detailFails = false;
    ask(ordinary);
    await settle();
    expect(mainChat().currentId()).toBe(ordinary);
    expect(threadTitle()).toBe("Wander");
    expect(pinRequest()).toBeNull();
  });

  test(`a hidden thread that is private stays hidden when ${how}`, async () => {
    await hiddenUnfiled(secret, true);
    detailFails = false;
    // Another window has the area open, so the backend serves the thread to this one too.
    unlocked = true;
    ask(secret);
    await settle();
    expect(mainChat().currentId()).toBeNull();
    expect(threadTitle()).toBe("Private thread");
  });
}

test("a thread whose first read is still out when the area locks is asked about at once", async () => {
  threads = [{ id: "s", title: "Slow", unlisted: true }, ...threads];
  holdDetail = new Promise(() => {});
  await visit("/chat/s");
  expect(mainChat().filing()).toBe("unknown");
  holdDetail = null;
  unlocked = false;
  markLocked();
  await settle();
  expect(mainChat().currentId()).toBe("s");
  expect(threadTitle()).toBe("Slow");
  expect(pinRequest()).toBeNull();
});

test("a thread the list still calls ordinary is hidden for good once the backend refuses it", async () => {
  await visit("/calendar");
  threads = threads.map((t) => (t.id === "a" ? { ...t, private: true } : t));
  listFails = true;
  unlocked = false;
  markLocked();
  openThread("a");
  await settle();
  settlePin(false);
  await settle();
  expect(mainChat().isShut("a")).toBe(true);
  expect(mainChat().currentId()).toBeNull();
  expect(threadTitle()).toBe("Private thread");
  expect(pinRequest()).toBeNull();
  expect(detailReads).toEqual(["a"]);
});

/** Another window moves thread `a` to Private, which this one's list hasn't heard. */
function moveUnheard(): void {
  listFails = true;
  threads = threads.map((t) => (t.id === "a" ? { ...t, private: true } : t));
}

test("a thread another window moved to Private is hidden once the area locks", async () => {
  await visit("/chat/a");
  rememberScroll("s1:s1::diary/may.md", 10, true);
  moveUnheard();
  expect(mainChat().filing()).toBe("ordinary");
  setArea(false, { byOperator: true });
  await settle();
  expect(mainChat().currentId()).toBeNull();
  expect(mainChat().stream.messages).toHaveLength(0);
  expect(threadTitle()).toBe("Private thread");
  expect(pinRequest()).toBeNull();
  expect(onDisk()).not.toContain("diary");
});

/** Longer than the wait before a stream that closed is opened again. */
const reopened = async (): Promise<void> => {
  await new Promise((r) => setTimeout(r, 600));
  await settle();
};

/** A turn streaming on thread `a`, with every error toast from here on. */
async function streamingTurn() {
  await visit("/chat/a");
  const chat = mainChat();
  void chat.stream.send("go");
  await settle();
  runs.get("run-a")!.say({ type: "answer.delta", text: "dear diary" });
  await settle();
  expect(JSON.stringify(chat.stream.messages)).toContain("dear diary");
  streamReads = [];
  return { chat, errors: spyOn(toast, "error") };
}

test("a run whose stream the lock cuts shows the locked thread, not a lost connection", async () => {
  const { chat, errors } = await streamingTurn();
  // Another window moved the thread and locked the area: this one has heard of neither.
  moveUnheard();
  unlocked = false;
  runs.get("run-a")!.cut();
  await reopened();
  expect(streamReads).toEqual(["run-a"]);
  expect(chat.currentId()).toBeNull();
  expect(chat.stream.messages).toHaveLength(0);
  expect(chat.stream.detached()).toBe(false);
  expect(threadTitle()).toBe("Private thread");
  expect(pinRequest()?.mode).toBe("unlock");
  await reopened();
  expect(streamReads).toEqual(["run-a"]);
  expect(errors).not.toHaveBeenCalled();
  errors.mockRestore();
});

test("a refused stream leads to the locked thread with the lock's own read failing", async () => {
  const { chat, errors } = await streamingTurn();
  moveUnheard();
  unlocked = false;
  statusFails = true;
  runs.get("run-a")!.cut();
  await reopened();
  expect(chat.currentId()).toBeNull();
  expect(threadTitle()).toBe("Private thread");
  expect(errors).not.toHaveBeenCalled();
  errors.mockRestore();
});

test("a run whose stream only drops is picked up where it was", async () => {
  const { chat, errors } = await streamingTurn();
  runs.get("run-a")!.cut();
  await reopened();
  expect(streamReads).toEqual(["run-a"]);
  expect(chat.currentId()).toBe("a");
  expect(chat.stream.sending()).toBe(true);
  expect(threadTitle()).toBe("Alpha");
  expect(pinRequest()).toBeNull();
  expect(errors).not.toHaveBeenCalled();
  errors.mockRestore();
});

test("a view the lock refuses hides its thread the same way", async () => {
  await visit("/chat/a");
  moveUnheard();
  unlocked = false;
  await mainChat().refusedByLock("a");
  await settle();
  expect(mainChat().currentId()).toBeNull();
  expect(threadTitle()).toBe("Private thread");
  expect(pinRequest()?.mode).toBe("unlock");
});

test("a refusal from a lock that has opened again leaves no prompt over the thread", async () => {
  await visit("/chat/a");
  moveUnheard();
  await mainChat().refusedByLock("a");
  await settle();
  expect(mainChat().currentId()).toBe("a");
  expect(pinRequest()).toBeNull();

  // The read that asks for the PIN itself: refused, and the area open by the time it looks.
  unlocked = false;
  const run = withPrivateAccess(async () => {
    if (unlocked) return "read";
    unlocked = true;
    throw { status: 403, detail: "private_locked" };
  });
  await settle();
  expect(pinRequest()).toBeNull();
  expect(await run).toBe("read");
});

test("a thread moved to Private while the area is locked is hidden when the window is back", async () => {
  await visit("/chat/a");
  setArea(false, { byOperator: true });
  await settle();
  expect(mainChat().currentId()).toBe("a");
  moveUnheard();
  focusWindow();
  await settle();
  expect(mainChat().currentId()).toBeNull();
  expect(threadTitle()).toBe("Private thread");
});

test("the lock and a focus only ask about an ordinary thread, and leave its run alone", async () => {
  await visit("/chat/a");
  rememberScroll("a:transcript", 10, true);
  const chat = mainChat();
  void chat.stream.send("go");
  await settle();
  const messages = chat.stream.messages.map((m) => m.id);
  const onThread = chat.holdSeat();
  const scrolls = onDisk();
  detailReads = [];
  filingChecks = [];
  focusWindow();
  await settle();
  expect(filingChecks).toEqual([]);
  setArea(false, { byOperator: true });
  await settle();
  expect(filingChecks).toEqual(["a"]);
  focusWindow();
  await settle();
  expect(filingChecks).toEqual(["a", "a"]);
  expect(detailReads).toEqual([]);
  expect(onThread()).toBe(true);
  expect(chat.history()).toBe("ready");
  expect(chat.stream.sending()).toBe(true);
  expect(chat.stream.messages.map((m) => m.id)).toEqual(messages);
  expect(onDisk()).toBe(scrolls);
  expect(threadTitle()).toBe("Alpha");
});

test("a history read before a thread was moved to Private doesn't file it again", async () => {
  const page = await visit("/chat/a");
  threads = threads.map((t) => (t.id === "a" ? { ...t, private: true } : t));
  refreshSessions();
  await settle();
  // A failed read leaves the last one held.
  detailFails = true;
  openThread("b");
  await settle();
  page.back();
  await settle();
  expect(mainChat().currentId()).toBe("a");
  expect(mainChat().filing()).toBe("private");
});

test("a lock leaves an ordinary thread open", async () => {
  await visit("/chat/a");
  lockUnreachable();
  await settle();
  expect(mainChat().currentId()).toBe("a");
  expect(threadTitle()).toBe("Alpha");
  expect(pinRequest()).toBeNull();
});

test("the shared list drops private rows with the lock, and has them back after it", async () => {
  threads = [{ id: "p", title: "Diary", private: true }, ...threads];
  refreshSessions();
  await visit("/");
  const ids = () => useChatSessions()()?.map((s) => s.id);
  expect(ids()).toEqual(["p", "a", "b"]);
  lockUnreachable();
  await settle();
  expect(ids()).toEqual(["a", "b"]);
  setArea(true);
  await settle();
  expect(ids()).toEqual(["p", "a", "b"]);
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

test("an act that ends after the lock names nothing of a private thread, but does of others", async () => {
  threads = [{ id: "p", title: "Diary", private: true }, ...threads];
  refreshSessions();
  const errors = spyOn(toast, "error").mockReturnValue(0);
  await visit("/chat/p");
  const ofPrivate = threadToast(roomThread());
  const ofOrdinary = threadToast("a");
  ofPrivate.error("diary.md was left as it is.");
  setArea(false);
  await settle();
  ofPrivate.error("diary.md was left as it is.");
  ofOrdinary.error("notes.md was left as it is.");
  expect(errors.mock.calls.map(([said]) => said)).toEqual([
    "diary.md was left as it is.",
    "Couldn't finish something in a private thread.",
    "notes.md was left as it is.",
  ]);
  errors.mockRestore();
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

const DRAFTS = ["chat", "edits", "agent"];
/** Text under each of a thread's keys. */
function writeIn(id: string): void {
  for (const kind of DRAFTS) saveDraft(`${kind}:${id}`, `words in ${id}`);
}
const kept = (id: string): string[] =>
  DRAFTS.filter((kind) => stored.has(`heph.draft.${kind}:${id}`));

test("deleting a thread drops everything typed in it, and what is typed after", async () => {
  await visit("/chat/a");
  writeIn("a");
  writeIn("b");
  await deleteConversation("a");
  expect(kept("a")).toEqual([]);
  saveDraft("chat:a", "a late keystroke");
  await settle();
  expect(kept("a")).toEqual([]);
  expect(kept("b")).toEqual(DRAFTS);
});

test("a thread deleted from another window takes its text along, and its sub-agents' too", async () => {
  threads = [...threads, { id: "child", title: "Child", unlisted: true }];
  await visit("/chat/a");
  writeIn("b");
  writeIn("child");
  threads = threads.filter((t) => t.id === "a");
  refreshSessions();
  await settle();
  expect([kept("b"), kept("child")]).toEqual([[], []]);
});

test("text in a thread that is only missing from the list stays", async () => {
  threads = [...threads, { id: "elsewhere", title: "Other", unlisted: true }];
  await visit("/chat/a");
  writeIn("elsewhere");
  saveDraft("chat:new", "no thread yet");
  threads = threads.filter((t) => t.id !== "b");
  refreshSessions();
  await settle();
  expect(kept("elsewhere")).toEqual(DRAFTS);
  expect(loadDraft("chat:new")).toBe("no thread yet");
});

test("a deletion the backend can't confirm drops nothing", async () => {
  await visit("/chat/a");
  writeIn("b");
  threads = threads.filter((t) => t.id === "a");
  detailFails = true;
  refreshSessions();
  await settle();
  expect(kept("b")).toEqual(DRAFTS);
});

test("deleting every thread keeps only the text of those left in place", async () => {
  threads = [
    ...threads,
    { id: "busy", title: "Busy" },
    { id: "elsewhere", title: "Other", unlisted: true },
  ];
  refreshSessions();
  await visit("/chat/a");
  for (const id of ["a", "b", "busy", "elsewhere"]) writeIn(id);
  await clearData("chats");
  await settle();
  expect(["a", "b", "busy", "elsewhere"].map(kept)).toEqual([
    [],
    [],
    DRAFTS,
    [],
  ]);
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
