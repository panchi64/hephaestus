/**
 * A turn's work beside its answer, in the real app: a run streams in, and the text being read
 * keeps its place through every hand-over. `blocks.test.ts` holds what goes where;
 * `workPlacement.test.ts` holds the widths.
 */
import {
  afterAll,
  afterEach,
  beforeAll,
  describe,
  expect,
  test,
} from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";
import {
  EMPTY_WORKSPACE,
  eventStream,
  json,
  OPENING,
  useStandInBackend,
} from "../../../test/standInBackend";

const NOW = new Date().toISOString();
const ANSWER =
  "Orders are lost after the third retry. Nothing reads that queue.";
const FIRST = "I'll start with the queue.";
const SECOND = "Retries are set in config. Checking the tests.";

const question = {
  id: "u",
  role: "user",
  content: "Where do orders go?",
  tools: [],
  created_at: NOW,
};
const call = (id: string, name: string, over: object = {}) => ({
  id,
  name,
  args: { path: `src/${id}.py` },
  status: "ok",
  result: "12 lines",
  ...over,
});
const settled = (tools: ReturnType<typeof call>[]) => ({
  id: "a",
  role: "assistant",
  content: ANSWER,
  tools,
  segments: [
    ...tools.map(({ id }) => ({ kind: "tool", tool_call_id: id })),
    { kind: "text", text: ANSWER },
  ],
  created_at: NOW,
});
const agent = {
  id: "s1",
  conversation_id: "c1",
  run_id: "r1",
  handle: "finder",
  callsign: "KALĒ-01",
  agent_class: "Kourai",
  name: "explorer",
  task: "Look for the queue.",
  tasks: [],
  status: "running",
  summary: null,
  error: null,
  context_used: null,
  context_window: null,
  started_at: NOW,
  ended_at: null,
  parent_conversation_id: "t",
  depth: 1,
  opened: false,
};

let messages: object[] = [];
let agents: object[] = [];
let running = false;
let run: ReadableStreamDefaultController<string> | undefined;
let seq = 0;
const say = (type: string, payload: object = {}): void =>
  run?.enqueue(
    `id: ${++seq}\ndata: ${JSON.stringify({ type, seq, ts: NOW, ...payload })}\n\n`,
  );
const hangUp = (): void => {
  running = false;
  run?.close();
  run = undefined;
};
const read = (id: string): void =>
  say("tool.started", {
    tool_call_id: id,
    name: "files_read_file",
    args: { path: `src/${id}.py` },
  });
const done = (id: string): void =>
  say("tool.completed", {
    tool_call_id: id,
    name: "files_read_file",
    result: "12 lines",
  });

const row = {
  id: "t",
  title: "Lost orders",
  private: false,
  created_at: NOW,
  updated_at: NOW,
  message_count: 2,
  preview: null,
  model: null,
};
useStandInBackend({ ...OPENING, ...EMPTY_WORKSPACE }, (pathname) => {
  if (pathname === "/conversations") return json([row]);
  if (pathname === "/conversations/t/subagents")
    return json({ subagents: agents, latest_run_id: null });
  if (pathname === "/conversations/t")
    return json({
      ...row,
      messages,
      context: null,
      permission_level: "auto",
      active_run: running
        ? {
            id: "run",
            kind: "chat",
            status: "running",
            last_seq: 0,
            prompt_message_id: "u",
          }
        : null,
    });
  if (pathname === "/runs/run/events")
    return eventStream((controller) => {
      run = controller;
      seq = 0;
      say("run.started", { run_id: "run", kind: "chat", protocol_version: 1 });
    });
  return undefined;
});
const ORIGIN = useDevServer();

let view: Bun.WebView;
const js = <T>(source: string): Promise<T> => view.evaluate<T>(source);
const until = (what: string, source: string): Promise<void> =>
  waitFor(what, async () => Boolean(await js(source)), 15_000, 30);
const shows = (text: string): Promise<void> =>
  until(
    text,
    `document.querySelector("main").innerText.includes(${JSON.stringify(text)})`,
  );
const LANE = `document.querySelector('main section[aria-label="Work"]')`;
const WORK = `document.querySelector('main button[aria-label^="Work, "]')`;
/** The box of the passage in the chat, not the log, that holds `text`. */
const boxOf = (text: string): Promise<{ x: number; y: number; w: number }> =>
  js(`(() => {
    const el = [...document.querySelectorAll("main .heph-prose")].find((e) => e.textContent.includes(${JSON.stringify(text)}));
    const { x, y, width } = el.getBoundingClientRect();
    return { x: Math.round(x), y: Math.round(y), w: Math.round(width) };
  })()`);
const inChat = (text: string): Promise<boolean> =>
  js(
    `[...document.querySelectorAll("main .heph-prose")].some((e) => e.textContent.includes(${JSON.stringify(text)}))`,
  );
const settle = (): Promise<void> => Bun.sleep(400);

async function open(width: number): Promise<void> {
  await view.navigate(`${ORIGIN}/chat/t`);
  await view.resize(width, 900);
  await shows("Where do orders go?");
  // The turns rise as they arrive.
  await settle();
}

beforeAll(() => {
  view = new Bun.WebView({ headless: true, width: 1920, height: 900 });
});
afterEach(async () => {
  expect(await js("globalThis.__SOLID_DIAGNOSTIC_STACKS__")).toEqual([]);
});
afterAll(() => view.close());

describe("a run played through", () => {
  test.each([
    ["lane", 1920],
    ["ribbon", 1300],
    ["strip", 900],
  ])(
    "beside a %s, what is being read keeps its place",
    async (placement, width) => {
      messages = [question];
      agents = [];
      running = true;
      run = undefined;
      await open(width);
      await waitFor("the run to be followed", async () => !!run, 15_000, 30);

      say("answer.delta", { text: FIRST });
      await shows(FIRST);
      read("queue");
      await until("the work", `!!(${LANE} ?? ${WORK})`);
      expect(await js<boolean>(`!!${LANE}`)).toBe(placement === "lane");
      expect(await inChat(FIRST)).toBe(true);
      expect(
        await js<boolean>(`!!document.querySelector("main .heph-prose-dim")`),
      ).toBe(true);
      await settle();
      const reading = await boxOf(FIRST);

      done("queue");
      say("answer.delta", { text: SECOND });
      await until("the newer message", `(${inChatSource(SECOND)})`);
      expect(await inChat(FIRST)).toBe(false);
      await settle();
      expect(await boxOf(SECOND)).toEqual(reading);

      read("tests");
      done("tests");
      say("answer.delta", { text: ANSWER });
      await until("the answer", `(${inChatSource("third retry")})`);
      await settle();
      const streaming = await boxOf("third retry");
      expect(streaming).toEqual(reading);

      running = false;
      messages = [
        question,
        settled([
          call("queue", "files_read_file"),
          call("tests", "files_read_file"),
        ]),
      ];
      say("run.ended", { outcome: "done", detail: null });
      hangUp();
      await until("the lane to give way", `!${LANE} && !!${WORK}`);
      await settle();
      expect(await boxOf("third retry")).toEqual(streaming);
      expect(await js<string>(`${WORK}.ariaLabel`)).toBe("Work, 2 steps");
    },
    60_000,
  );
});

describe("a lane taller than its message", () => {
  const remark = (i: number): string => `Checking file number ${i}.`;
  const bars = (): Promise<number> =>
    js(`document.querySelectorAll("main [data-tick]").length`);
  const folds = (): Promise<number> => js(`globalThis.folds`);
  const start = async (): Promise<void> => {
    messages = [question];
    agents = [];
    running = true;
    run = undefined;
    await open(1920);
    await waitFor("the run to be followed", async () => !!run, 15_000, 30);
    await js(`(() => {
      globalThis.folds = 0;
      globalThis.arrivals = 0;
      new MutationObserver((all) => {
        for (const { addedNodes } of all)
          for (const node of addedNodes)
            if (node.classList?.contains("heph-fold")) {
              globalThis.folds += 1;
              globalThis.arrivals += node.getAnimations({ subtree: true })
                .filter((a) => a.animationName === "heph-reveal-fade" || a.effect.target.classList.contains("heph-fade-in")).length;
            }
      }).observe(document.querySelector("main"), { childList: true, subtree: true });
    })()`);
  };
  const work = (from: number, to: number): void => {
    for (let i = from; i < to; i++) {
      say("answer.delta", { text: remark(i) });
      read(`f${i}`);
      done(`f${i}`);
    }
  };
  /** How far the lane stands below the message beside it. */
  const overhang = (text: string): Promise<number> =>
    js(`(() => {
      const el = [...document.querySelectorAll("main .heph-prose")].find((e) => e.textContent.includes(${JSON.stringify(text)}));
      return ${LANE}.getBoundingClientRect().bottom - el.getBoundingClientRect().bottom;
    })()`);
  const end = (count: number): void => {
    running = false;
    const calls = Array.from({ length: count }, (_, i) =>
      call(`f${i}`, "files_read_file"),
    );
    messages = [question, settled(calls)];
    say("answer.delta", { text: ANSWER });
    say("run.ended", { outcome: "done", detail: null });
    hangUp();
  };

  test("writes every row while they fit, and folds the oldest into bars past that", async () => {
    await start();
    work(0, 2);
    await until("the second remark", `(${inChatSource(remark(1))})`);
    await settle();
    expect(await bars()).toBe(0);
    const reading = await boxOf(remark(1));

    work(2, 9);
    await until("the last remark", `(${inChatSource(remark(8))})`);
    expect(await boxOf(remark(8))).toEqual(reading);
    await settle();
    expect(await boxOf(remark(8))).toEqual(reading);
    expect(await overhang(remark(8))).toBeLessThanOrEqual(100);
    const stacked = await bars();
    expect(stacked).toBeGreaterThan(0);
    expect(await folds()).toBeGreaterThan(0);
    expect(await js<boolean>(`!!document.querySelector(".heph-fold")`)).toBe(
      false,
    );

    // The bars open the panel on every step, and the lane stays as it is.
    const rows = `${LANE}.querySelectorAll("button[title]").length`;
    const few = await js<number>(rows);
    await js(`${WORK}.click()`);
    await until(
      "every step",
      `document.querySelectorAll(".fixed.z-50 [data-stretch]").length === 9`,
    );
    expect(await js<number>(rows)).toBe(few);
    // With the caret still in the composer, where Escape would otherwise stop the run.
    await js(`document.querySelector("main textarea").focus()`);
    await view.press("Escape");
    await until(
      "the panel to close",
      `!document.querySelector(".fixed.z-50 [data-stretch]")`,
    );
    expect(await bars()).toBe(stacked);

    const before = await folds();
    end(9);
    await until("the lane to give way", `!${LANE} && !!${WORK}`);
    expect(await folds()).toBe(before + 1);
    // The rows stay readable as they fold, rather than fading in a second time.
    expect(await js<number>("globalThis.arrivals")).toBe(0);
    await settle();
    expect(await js<string>(`${WORK}.ariaLabel`)).toBe("Work, 9 steps");
    expect(await js<boolean>(`!!document.querySelector(".heph-fold")`)).toBe(
      false,
    );
  }, 60_000);

  test("folds without moving anything as a thread opens, or under reduced motion", async () => {
    await start();
    work(0, 9);
    await until("the last remark", `(${inChatSource(remark(8))})`);
    await settle();
    expect(await bars()).toBeGreaterThan(0);
    expect(await folds()).toBe(0);

    await js(`(() => {
      const real = globalThis.matchMedia.bind(globalThis);
      globalThis.matchMedia = (query) =>
        query.includes("reduced-motion") ? { matches: query.includes("reduce)") } : real(query);
    })()`);
    work(9, 12);
    await until("the last remark", `(${inChatSource(remark(11))})`);
    end(12);
    await until("the lane to give way", `!${LANE} && !!${WORK}`);
    expect(await folds()).toBe(0);
  }, 60_000);
});

describe("the log of a finished turn", () => {
  const OPEN = `document.querySelector(".fixed.z-50 [data-stretch]")`;
  beforeAll(() => {
    running = false;
    messages = [question, settled([call("a", "files_read_file")])];
  });

  test.each([1920, 1300])(
    "in a window %d wide, opens over the chat by keyboard and shuts with Escape",
    async (width) => {
      await open(width);
      await until("the ribbon", `!!${WORK}`);
      const before = await boxOf("third retry");
      await js(`${WORK}.focus()`);
      await view.press("Enter");
      await until("the panel", `!!${OPEN}`);
      expect(await js<boolean>(`!!${LANE}`)).toBe(false);
      expect(await boxOf("third retry")).toEqual(before);
      await view.press("Escape");
      await until("the panel to close", `!${OPEN}`);
      expect(await js<boolean>(`document.activeElement === ${WORK}`)).toBe(
        true,
      );
    },
    60_000,
  );

  test("opens in place where there is no margin", async () => {
    await open(900);
    await until("the strip", `!!${WORK}`);
    await js(`${WORK}.click()`);
    // By the room they take: a shut log is folded flat before it is taken out.
    const rows = `(() => {
      const answer = [...document.querySelectorAll("main .heph-prose")].at(-1);
      return answer.getBoundingClientRect().top - ${WORK}.getBoundingClientRect().bottom > 20;
    })()`;
    await until("the rows", rows);
    await js(`${WORK}.click()`);
    await until("the rows to go", `!(${rows})`);

    // The turn's own menu opens it too, and the strip still shuts it after.
    await js(
      `[...document.querySelectorAll('main [aria-label="Turn actions"]')].at(-1).click()`,
    );
    await until("the menu", `!!document.querySelector("[role=menuitem]")`);
    await js(
      `[...document.querySelectorAll("[role=menuitem]")].find((b) => b.textContent.includes("Expand all")).click()`,
    );
    await until("the rows again", rows);
    await js(`${WORK}.click()`);
    await until("the rows to go again", `!(${rows})`);
  }, 60_000);

  test("isn't offered when the chat shows every step already", async () => {
    messages = [
      question,
      settled([
        call("p", "files_read_file", {
          status: "error",
          error: "The disk went away",
          platform: true,
        }),
      ]),
    ];
    await open(1300);
    await until(
      "the marks",
      `!!document.querySelector('main [role=img][aria-label^="1 step"]')`,
    );
    expect(await js<boolean>(`!!${WORK}`)).toBe(false);
  }, 60_000);
});

test("a platform failure and a running sub-agent stay in the chat", async () => {
  running = false;
  agents = [agent];
  messages = [
    question,
    settled([
      call("a", "files_read_file"),
      call("b", "files_read_file", {
        status: "error",
        error: "The disk went away",
        platform: true,
      }),
      call("c", "agents_spawn", { agent: "finder" }),
    ]),
  ];
  await open(1300);
  await until("the ribbon", `!!${WORK}`);
  expect(
    await js<boolean>(`!!document.querySelector("main [data-stretch]")`),
  ).toBe(false);
  await shows("The disk went away");
  await shows("KALĒ-01 · finder");
}, 60_000);

test("a stretch of the lane opens the panel at its steps, below the panel's header", async () => {
  running = true;
  agents = [];
  run = undefined;
  messages = [question];
  await open(1920);
  await waitFor("the run to be followed", async () => !!run, 15_000, 30);
  for (const [remark, from] of [
    [FIRST, 0],
    [SECOND, 20],
  ] as const) {
    say("answer.delta", { text: remark });
    for (let i = from; i < from + 20; i++) {
      read(`f${i}`);
      done(`f${i}`);
    }
  }
  const stretch = `[...(${LANE}?.querySelectorAll("button") ?? [])].filter((b) => b.textContent.includes("20 steps")).at(-1)`;
  await until(
    "the second stretch",
    `(${inChatSource(SECOND)}) && !!${stretch}`,
  );
  await settle();
  await js(`${stretch}.click()`);
  await until(
    "the panel",
    `document.querySelectorAll(".fixed.z-50 [data-stretch]").length === 2`,
  );
  await settle();
  const [header, first, bottom] = await js<[number, number, number]>(`(() => {
    const panel = document.querySelector(".fixed.z-50:has([data-stretch])");
    const edge = (el) => el.getBoundingClientRect();
    return [edge(panel.querySelector(".sticky")).bottom, edge([...panel.querySelectorAll("[data-stretch]")].at(-1)).top, edge(panel).bottom].map(Math.round);
  })()`);
  expect(first).toBeGreaterThanOrEqual(header);
  expect(first).toBeLessThan(bottom);
  await view.press("Escape");
  hangUp();
}, 60_000);

test("the side panel takes the lane's margin, and gives it back", async () => {
  running = true;
  agents = [agent];
  run = undefined;
  messages = [question];
  await open(1920);
  await waitFor("the run to be followed", async () => !!run, 15_000, 30);
  read("queue");
  done("queue");
  await until("the lane", `!!${LANE}`);
  await js(
    `document.querySelector('button[aria-label="Open side panel"]').click()`,
  );
  await until("the ribbon again", `!${LANE} && !!${WORK}`);
  await js(
    `document.querySelector('button[aria-label="Close side panel"]').click()`,
  );
  await until("the lane again", `!!${LANE}`);
  hangUp();
}, 60_000);

test("an approval is asked for in the composer's place while the work waits", async () => {
  running = true;
  agents = [];
  run = undefined;
  messages = [question];
  await open(1920);
  await waitFor("the run to be followed", async () => !!run, 15_000, 30);
  read("queue");
  done("queue");
  say("tool.started", { tool_call_id: "m", name: "mail_send", args: {} });
  say("approval.required", {
    tool_call_id: "m",
    name: "mail_send",
    args: {},
    summary: "Send the report to Dana",
    explanation: null,
  });
  await shows("Send the report to Dana");
  await shows("Waiting for your approval");
  hangUp();
}, 60_000);

test("reasoning is a live step, and its text streams once it is opened", async () => {
  running = true;
  run = undefined;
  messages = [question];
  await open(1920);
  await waitFor("the run to be followed", async () => !!run, 15_000, 30);
  say("thinking.delta", { text: "The queue is first. " });
  await until("the lane", `!!${LANE}?.innerText.includes("Reasoning")`);
  expect(await js<string>("document.body.innerText")).not.toContain(
    "The queue is first.",
  );
  await js(
    `[...${LANE}.querySelectorAll("button")].find((b) => b.textContent.includes("Reasoning")).click()`,
  );
  await until(
    "the text",
    `document.body.textContent.includes("The queue is first.")`,
  );
  say("thinking.delta", { text: "Then the worker." });
  await until(
    "more of it",
    `document.body.textContent.includes("Then the worker.")`,
  );

  // The row it was opened from goes as the step ends; the panel stays within the window.
  for (let i = 0; i < 40; i++) {
    read(`g${i}`);
    done(`g${i}`);
  }
  await until(
    "the steps",
    `document.querySelectorAll(".fixed.z-50 [data-stretch] ~ div").length >= 40`,
  );
  await settle();
  expect(
    await js<number>(
      `document.querySelector(".fixed.z-50:has([data-stretch])").getBoundingClientRect().bottom - window.innerHeight`,
    ),
  ).toBeLessThanOrEqual(0);
  hangUp();
}, 60_000);

function inChatSource(text: string): string {
  return `[...document.querySelectorAll("main .heph-prose")].some((e) => e.textContent.includes(${JSON.stringify(text)}))`;
}
