import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { API_BASE } from "~/lib/config";
import type { MessageDTO } from "../data/wire";
import type { ActiveRun, ChatMessage } from "../model";
import { createChatStream } from "./chatStream";

const row = (id: string, role: "user" | "assistant"): ChatMessage => ({
  id,
  role,
  content: role === "user" ? `asked in ${id}` : "",
  blocks: role === "assistant" ? [{ kind: "text", id: "t", text: id }] : [],
  createdAt: "",
});
const history: Record<string, ChatMessage[]> = {
  a: [row("a-1", "user"), row("a-2", "assistant")],
  b: [row("b-1", "user"), row("b-2", "assistant")],
};

/** A write the test answers itself. */
interface Held {
  path: string;
  body: unknown;
  accept: (body: unknown) => void;
  refuse: (status: number) => void;
}

const realFetch = globalThis.fetch;
let held: Held[] = [];
/** Every other request, answered at once. */
let read: string[] = [];
/** Runs whose event stream was opened. A stream stays open until it is aborted. */
let opened: string[] = [];
/** The run the backend reports live on thread `a`. */
let liveOnA: string | null = null;
/** What the backend answers a read of the thread with, when not its bare prompt. */
let stored: MessageDTO[] | null = null;

const holds = (path: string): boolean =>
  path.startsWith("/chat") || /\/(compact|cancel)$/.test(path);

const reply = (body: unknown, status = 200): Response =>
  new Response(JSON.stringify(body), { status });

function backend(input: string, init?: RequestInit): Promise<Response> {
  const path = input.slice(API_BASE.length);
  const run = /^\/runs\/(.+)\/events$/.exec(path)?.[1];
  if (run) {
    opened.push(run);
    return new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () =>
        reject(new DOMException("aborted", "AbortError")),
      );
    });
  }
  if (init?.method === "POST" && holds(path))
    return new Promise((resolve) => {
      held.push({
        path,
        body: JSON.parse(String(init.body)),
        accept: (body) => resolve(reply(body)),
        refuse: (status) => resolve(reply({ detail: "no" }, status)),
      });
    });
  read.push(path);
  if (path.includes("rewind"))
    return Promise.resolve(reply({ detail: "" }, 404));
  const thread = /^\/conversations\/(\w+)$/.exec(path)?.[1];
  if (thread)
    return Promise.resolve(
      reply({
        messages: stored ?? [
          { id: `${thread}-1`, role: "user", content: "", tools: [] },
        ],
        context: null,
        active_run:
          thread === "a" && liveOnA
            ? {
                id: liveOnA,
                kind: "chat",
                status: "running",
                last_seq: 0,
                prompt_message_id: "a-1",
              }
            : null,
      }),
    );
  return Promise.resolve(reply({ items: [], run_id: null }));
}

beforeEach(() => {
  held = [];
  read = [];
  opened = [];
  liveOnA = null;
  stored = null;
  globalThis.fetch = Object.assign(
    (input: string | URL | Request, init?: RequestInit) =>
      backend(String(input), init),
    { preconnect: realFetch.preconnect },
  );
});
afterEach(() => {
  globalThis.fetch = realFetch;
});

function room(first: string | null) {
  const [key, setKey] = createSignal<string | null>(first);
  const [activeRun, setActiveRun] = createSignal<ActiveRun | null>(null);
  const [visit, setVisit] = createSignal(0);
  let adoptions = 0;
  const { stream, dispose } = createRoot((end) => ({
    stream: createChatStream(() => history[key() ?? ""], key, {
      ephemeral: true,
      activeRun,
      visit,
      onSendAccepted: () => adoptions++,
    }),
    dispose: end,
  }));
  flush();
  return {
    stream,
    adoptions: () => adoptions,
    startAnother: () => {
      setVisit((n) => n + 1);
      flush();
    },
    setActiveRun,
    open: (id: string | null) => {
      setKey(id);
      flush();
    },
    ids: () => stream.messages.map((m) => m.id),
    end: async () => {
      dispose();
      await settle();
    },
  };
}
type Stream = ReturnType<typeof room>["stream"];

const settle = async (): Promise<void> => {
  await Bun.sleep(5);
  flush();
};

const onA = { conversation_id: "a", run_id: "run-a" };
const onB = { conversation_id: "b", run_id: "run-b" };

describe("opening another thread while a send is out", () => {
  test.each(["a", null])(
    "an accepted send from %s leaves the open thread alone",
    async (from) => {
      const r = room(from);
      const sent = r.stream.send("for a", []);
      r.open("b");
      held[0].accept(onA);

      expect(await sent).toBe(true);
      await settle();
      expect(r.stream.conversationId()).toBe("b");
      expect(r.ids()).toEqual(["b-1", "b-2"]);
      expect(r.stream.sending()).toBe(false);
      expect(opened).toEqual([]);

      // The next message goes to the thread on screen.
      const next = r.stream.send("for b", []);
      expect(held[1].body).toMatchObject({ conversation_id: "b" });
      held[1].refuse(500);
      expect(await next).toBe(false);
      await r.end();
    },
  );

  test("another new thread is not taken over by the one before it", async () => {
    const r = room(null);
    const sent = r.stream.send("for the first", []);
    expect(r.ids()).toHaveLength(2);
    r.startAnother();
    expect(r.ids()).toEqual([]);
    expect(r.stream.sending()).toBe(false);

    held[0].accept(onA);
    expect(await sent).toBe(true);
    await settle();
    expect(r.stream.conversationId()).toBeNull();
    expect(r.adoptions()).toBe(0);
    expect(r.ids()).toEqual([]);
    expect(opened).toEqual([]);
    await r.end();
  });

  test("a second message before the thread exists goes back to its composer whole", async () => {
    const r = room(null);
    void r.stream.send("the first", []);
    expect(await r.stream.send("the second", ["u1"])).toBe(false);
    expect(held).toHaveLength(1);
    expect(r.stream.undeliveredDraft()).toBeNull();
    held[0].accept(onA);
    await settle();
    await r.end();
  });

  test("a new thread taking its id keeps its turn", async () => {
    const r = room(null);
    void r.stream.send("for the first", []);
    held[0].accept(onA);
    await settle();
    r.open("a");
    expect(r.adoptions()).toBe(1);
    expect(r.ids()).toHaveLength(2);
    expect(r.stream.sending()).toBe(true);
    expect(opened).toEqual(["run-a"]);
    await r.end();
  });

  test("a refused send leaves the open thread's turn running", async () => {
    const r = room("a");
    const sent = r.stream.send("for a", []);
    r.open("b");
    void r.stream.send("for b", []);
    held[1].accept(onB);
    await settle();
    const shown = r.ids();

    held[0].refuse(500);
    expect(await sent).toBe(false);
    await settle();
    expect(r.ids()).toEqual(shown);
    expect(r.stream.sending()).toBe(true);
    expect(r.stream.activeRunId()).toBe("run-b");
    await r.end();
  });

  test("the run left behind streams when its thread is opened again", async () => {
    const r = room("a");
    const sent = r.stream.send("for a", []);
    r.open("b");
    held[0].accept(onA);
    await sent;

    r.open("a");
    r.setActiveRun({
      id: "run-a",
      kind: "chat",
      status: "running",
      lastSeq: 0,
      promptMessageId: "a-1",
    });
    flush();
    await settle();
    expect(opened).toEqual(["run-a"]);
    expect(r.stream.sending()).toBe(true);
    await r.end();
  });

  test("a thread reopened before the send is accepted picks its run up", async () => {
    const r = room("a");
    const sent = r.stream.send("for a", []);
    r.open("b");
    r.open("a");
    liveOnA = "run-a";
    held[0].accept(onA);
    await sent;
    await settle();
    expect(opened).toEqual(["run-a"]);
    expect(r.stream.activeRunId()).toBe("run-a");
    await r.end();
  });
});

describe("opening another thread while another op is out", () => {
  const ops: [string, (s: Stream) => Promise<unknown>][] = [
    ["regenerate", (s) => s.regenerate("a-2")],
    ["edit", (s) => s.edit("a-1", "asked again")],
    ["compact", (s) => s.compactNow()],
    ["compact and continue", (s) => s.compactAndContinue("a-2")],
  ];

  for (const [name, start] of ops)
    for (const outcome of ["accepted", "refused"] as const)
      test(`${name}, ${outcome}`, async () => {
        const r = room("a");
        const done = start(r.stream);
        await settle(); // past the rewind preview, to the write itself
        r.open("b");
        if (outcome === "accepted") held[0].accept(onA);
        else held[0].refuse(409);
        await done;
        await settle();
        expect(held).toHaveLength(1);
        expect(r.stream.conversationId()).toBe("b");
        expect(r.ids()).toEqual(["b-1", "b-2"]);
        expect(r.stream.sending()).toBe(false);
        expect(opened).toEqual([]);
        await r.end();
      });

  test("a stop leaves the turn of the thread opened since running", async () => {
    const r = room("a");
    void r.stream.send("for a", []);
    held[0].accept(onA);
    await settle();
    const stopped = r.stream.cancel();
    r.open("b");
    void r.stream.send("for b", []);
    held[2].accept(onB);
    await settle();

    held[1].accept({});
    await stopped;
    await settle();
    expect(r.stream.sending()).toBe(true);
    expect(r.stream.activeRunId()).toBe("run-b");
    expect(r.stream.messages.at(-1)?.streaming).toBe(true);
    expect(r.stream.messages.some((m) => m.blocked)).toBe(false);
    await r.end();
  });

  test("a send right after a stop keeps its turn", async () => {
    const r = room("a");
    void r.stream.send("first", []);
    held[0].accept(onA);
    await settle();
    const stopped = r.stream.cancel();
    held[1].accept({});
    await stopped;
    void r.stream.send("a correction", []);
    await settle(); // the stopped turn's re-read answers meanwhile
    expect(read).toContain("/conversations/a");
    expect(r.stream.sending()).toBe(true);
    expect(r.stream.messages.at(-2)?.content).toBe("a correction");
    expect(r.stream.messages.at(-1)?.streaming).toBe(true);

    held[2].accept({ conversation_id: "a", run_id: "run-2" });
    await settle();
    expect(opened).toEqual(["run-a", "run-2"]);
    expect(r.stream.sending()).toBe(true);
    await r.end();
  });

  test.each(["a", null])(
    "a stop pressed before the send from %s is answered stops its run",
    async (from) => {
      const r = room(from);
      void r.stream.send("first", []);
      let done = false;
      const stopped = r.stream.cancel().then(() => (done = true));
      flush();
      expect(r.stream.stopping()).toBe(true);
      await settle();
      expect(done).toBe(false);
      expect(held).toHaveLength(1);

      held[0].accept(onA);
      await settle();
      expect(held[1].path).toBe("/runs/run-a/cancel");
      held[1].accept({});
      await stopped;
      flush();
      expect(r.stream.stopping()).toBe(false);
      expect(r.stream.sending()).toBe(false);

      // A correction goes to the thread the first message made.
      void r.stream.send("a correction", []);
      expect(held[2].body).toMatchObject({ conversation_id: "a" });
      await r.end();
    },
  );

  test("a stop pressed before a refused send has nothing to stop", async () => {
    const r = room("a");
    const sent = r.stream.send("first", []);
    const stopped = r.stream.cancel();
    held[0].refuse(500);
    expect(await sent).toBe(false);
    await stopped;
    await settle();
    expect(held).toHaveLength(1);
    expect(r.stream.stopping()).toBe(false);
    expect(r.stream.sending()).toBe(false);
    expect(r.ids()).toEqual(["a-1", "a-2"]);
    await r.end();
  });

  test("a stop pressed before the operator leaves still stops the run", async () => {
    const r = room("a");
    void r.stream.send("first", []);
    const stopped = r.stream.cancel();
    r.open("b");
    held[0].accept(onA);
    await settle();
    expect(held[1].path).toBe("/runs/run-a/cancel");
    held[1].accept({});
    await stopped;
    expect(r.ids()).toEqual(["b-1", "b-2"]);
    expect(r.stream.stopping()).toBe(false);
    await r.end();
  });

  test("a second press joins the first", async () => {
    const r = room("a");
    void r.stream.send("first", []);
    held[0].accept(onA);
    await settle();
    const first = r.stream.cancel();
    expect(r.stream.cancel()).toBe(first);
    held[1].accept({});
    await first;
    expect(held).toHaveLength(2);
    await r.end();
  });

  for (const [name, start] of ops.slice(0, 3))
    test(`a stop pressed before ${name} is answered stops its run`, async () => {
      const r = room("a");
      void start(r.stream);
      await settle();
      const stopped = r.stream.cancel();
      held[0].accept(onA);
      await settle();
      expect(held[1].path).toBe("/runs/run-a/cancel");
      held[1].accept({});
      await stopped;
      expect(r.stream.sending()).toBe(false);
      await r.end();
    });

  test("a stopped regenerate shows the answer it gave back", async () => {
    const note = "regenerate unanswered: cancelled by the operator";
    stored = [
      { id: "a-1", role: "user", content: "asked in a-1", tools: [] },
      {
        id: "a-2",
        role: "assistant",
        content: "",
        tools: [],
        segments: [{ kind: "text", text: "the old answer" }],
        blocked_reason: note,
      },
    ];
    const r = room("a");
    void r.stream.regenerate("a-2");
    await settle();
    held[0].accept(onA);
    await settle();
    expect(r.stream.messages[1].blocks).toEqual([]);
    const stopped = r.stream.cancel();
    held[1].accept({});
    await stopped;

    const [prompt, back] = r.stream.messages;
    expect(prompt.blocked).toBe(false);
    expect(back.blocks?.[0]).toMatchObject({ text: "the old answer" });
    expect(back.blockedDetail).toBe(note);
    await r.end();
  });

  test("a reattach left behind does not re-read the thread opened since", async () => {
    const r = room("a");
    void r.stream.reattachRun("run-a", { fromSeq: 0, promptMessageId: "a-1" });
    await settle();
    expect(opened).toEqual(["run-a"]);
    r.open("b");
    await settle();
    expect(read).not.toContain("/conversations/b");
    await r.end();
  });
});
