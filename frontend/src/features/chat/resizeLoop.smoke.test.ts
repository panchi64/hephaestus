/** No resize observer in a thread resizes what another has already reported in the same frame,
 *  which the browser raises as a window error and the dev server covers the app with. */
import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  expect,
  test,
} from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";
import { MOD } from "../../../test/keys";
import {
  EMPTY_WORKSPACE,
  eventStream,
  json,
  OPENING,
  useStandInBackend,
} from "../../../test/standInBackend";

const NOW = new Date().toISOString();
const LONG = Array.from(
  { length: 40 },
  (_, i) => `Line ${i} of a long message that wraps in a narrow window.`,
).join("\n\n");
const turn = (id: string, role: string, content: string) => ({
  id,
  role,
  content,
  tools: [],
  created_at: NOW,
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
let messages: object[] = [];
let running = false;
let run: ReadableStreamDefaultController<string> | undefined;
let seq = 0;
const say = (type: string, payload: object = {}): void =>
  run?.enqueue(
    `id: ${++seq}\ndata: ${JSON.stringify({ type, seq, ts: NOW, ...payload })}\n\n`,
  );

useStandInBackend({ ...OPENING, ...EMPTY_WORKSPACE }, (pathname) => {
  if (pathname === "/conversations") return json([row]);
  if (pathname === "/conversations/t/subagents")
    return json({ subagents: [], latest_run_id: null });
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
  if (pathname === "/chat")
    return json({ conversation_id: "t", run_id: "run" });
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

/** Loads the shell, starts listening, then opens the thread without a page load. */
async function open(width: number): Promise<void> {
  await view.navigate(`${ORIGIN}/chat`);
  await view.resize(width, 900);
  await until(
    "the thread's row",
    `!!document.querySelector('[data-row-id="t"]')`,
  );
  await js(`(() => {
    globalThis.__loops = [];
    let fired = [];
    const Native = ResizeObserver;
    globalThis.ResizeObserver = class extends Native {
      constructor(callback) {
        super((entries, self) => {
          for (const { target, contentRect: r } of entries)
            fired.push(target.tagName + "." + String(target.className).slice(0, 50) + " " + Math.round(r.width) + "x" + Math.round(r.height));
          callback(entries, self);
        });
      }
    };
    const clear = () => { fired = []; requestAnimationFrame(clear); };
    clear();
    addEventListener("error", (e) => {
      if (e.message.includes("ResizeObserver")) __loops.push(fired.join(" | "));
    });
  })()`);
  await js(`document.querySelector('[data-row-id="t"]').click()`);
  await until(
    "the thread",
    `!!document.querySelector("main [data-message-id]")`,
  );
  await Bun.sleep(600);
}

beforeAll(() => {
  view = new Bun.WebView({ headless: true, width: 1920, height: 900 });
});
beforeEach(() => {
  running = false;
  run = undefined;
});
afterEach(async () => {
  expect(await js<string[]>("__loops")).toEqual([]);
});
afterAll(() => view.close());

test("opening a thread with a message long enough to fold", async () => {
  messages = [turn("u", "user", LONG), turn("a", "assistant", LONG)];
  await open(1300);
  await until(
    "the fold",
    `document.body.innerText.toLowerCase().includes("show more")`,
  );
}, 60_000);

test("a message that starts and stops folding as the window changes width", async () => {
  messages = Array.from({ length: 12 }, (_, i) =>
    turn(`u${i}`, "user", "Where do orders go? ".repeat(15 * (i + 1))),
  );
  await open(1920);
  const folds = new Set<number>();
  for (const width of [1300, 900, 600, 420, 600, 900, 1300, 1920]) {
    await view.resize(width, 900);
    await Bun.sleep(250);
    folds.add(
      await js<number>(
        `[...document.querySelectorAll("main button")].filter((b) => /show more/i.test(b.textContent)).length`,
      ),
    );
  }
  expect(folds.size).toBeGreaterThan(1);
}, 60_000);

test("a run that streams past the end of the view", async () => {
  running = true;
  messages = [turn("u", "user", LONG)];
  await open(1300);
  await waitFor("the run to be followed", async () => !!run, 15_000, 30);
  for (let i = 0; i < 40; i++) {
    if (i % 8 === 0) {
      const call = { tool_call_id: `q${i}`, name: "files_read_file" };
      say("tool.started", { ...call, args: { path: "src/queue.py" } });
      say("tool.completed", { ...call, result: "12 lines" });
    }
    say("answer.delta", { text: `Line ${i} of the answer.\n\n` });
    await Bun.sleep(40);
  }
  await Bun.sleep(400);
  run?.close();
}, 60_000);

test("a run whose lane folds its oldest rows", async () => {
  running = true;
  messages = [turn("u", "user", "Hello")];
  await open(1920);
  await waitFor("the run to be followed", async () => !!run, 15_000, 30);
  for (let i = 0; i < 14; i++) {
    const call = { tool_call_id: `r${i}`, name: "files_read_file" };
    say("answer.delta", { text: `Checking file number ${i}.` });
    say("tool.started", { ...call, args: { path: `src/r${i}.py` } });
    say("tool.completed", { ...call, result: "12 lines" });
    await Bun.sleep(80);
  }
  await until("the bars", `!!document.querySelector("main [data-tick]")`);
  await Bun.sleep(400);
  run?.close();
}, 60_000);

test("sending a message long enough to fold", async () => {
  messages = [turn("u", "user", "Hello"), turn("a", "assistant", "Hello")];
  await open(1300);
  await js(`(() => {
    const field = document.querySelector("main textarea");
    field.focus();
    field.value = ${JSON.stringify(LONG)};
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);
  await Bun.sleep(200);
  await js(
    `document.querySelector("main textarea").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", ${MOD}, bubbles: true, cancelable: true }))`,
  );
  await until(
    "the fold",
    `[...document.querySelectorAll("main button")].some((b) => /show more/i.test(b.textContent))`,
  );
  await Bun.sleep(600);
}, 60_000);

test("a panel of live work that outgrows the window", async () => {
  running = true;
  messages = [turn("u", "user", "Hello")];
  await open(1300);
  await view.resize(1300, 500);
  await waitFor("the run to be followed", async () => !!run, 15_000, 30);
  const step = (id: string): void => {
    const call = { tool_call_id: id, name: "files_read_file" };
    say("tool.started", { ...call, args: { path: `src/${id}.py` } });
    say("tool.completed", { ...call, result: "12 lines" });
  };
  step("first");
  say("answer.delta", { text: "Looking." });
  const work = `document.querySelector('main button[aria-label^="Work, "]')`;
  await until("the work", `!!${work}`);
  await js(`${work}.click()`);
  await until(
    "the panel",
    `!!document.querySelector(".fixed.z-50 [data-stretch]")`,
  );
  for (let i = 0; i < 30; i++) {
    step(`s${i}`);
    await Bun.sleep(40);
  }
  await Bun.sleep(400);
  expect(
    await js<number>(
      `document.querySelector(".fixed.z-50:has([data-stretch])").getBoundingClientRect().bottom - innerHeight`,
    ),
  ).toBeLessThanOrEqual(0);
  run?.close();
}, 60_000);

test("a menu too tall for the window", async () => {
  messages = [turn("u", "user", "Hello"), turn("a", "assistant", "Hello")];
  await open(1300);
  await view.resize(1300, 260);
  await js(
    `[...document.querySelectorAll('main [aria-label="Turn actions"]')].at(-1).click()`,
  );
  await until("the menu", `!!document.querySelector("[role=menuitem]")`);
  await Bun.sleep(400);
}, 60_000);
