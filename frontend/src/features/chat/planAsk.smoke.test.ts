/**
 * A plan waiting for approval, in the real app: it is asked about in one place, under the plan
 * where the panel covers the chat and in the composer's slot where it doesn't.
 */
import { afterAll, beforeAll, beforeEach, expect, test } from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";
import {
  EMPTY_WORKSPACE,
  eventStream,
  json,
  OPENING,
  useStandInBackend,
} from "../../../test/standInBackend";

const NOW = new Date().toISOString();
const TITLE = "Move orders to a durable queue";
const row = {
  id: "t",
  title: "Lost orders",
  private: false,
  created_at: NOW,
  updated_at: NOW,
  message_count: 1,
  preview: null,
  model: null,
};
let decided: unknown[] = [];
/** What the backend waits for before it takes an answer. */
let held: Promise<void> = Promise.resolve();
let refuse = false;

useStandInBackend({ ...OPENING, ...EMPTY_WORKSPACE }, async (path, request) => {
  if (path === "/conversations") return json([row]);
  if (path === "/conversations/t/plan")
    return json({
      title: TITLE,
      body: "## Why\n\nOrders are lost.\n\n## Approach\n\nUse a queue.",
      steps: ["Add the `queue`", "Move **every** order"],
      status: "pending",
      revision: 1,
    });
  if (path === "/conversations/t")
    return json({
      ...row,
      messages: [
        {
          id: "u",
          role: "user",
          content: "Plan it",
          tools: [],
          created_at: NOW,
        },
      ],
      context: null,
      permission_level: "plan",
      active_run: {
        id: "run",
        kind: "chat",
        status: "awaiting_input",
        last_seq: 0,
        prompt_message_id: "u",
      },
    });
  if (path === "/runs/run/approve") {
    decided.push(await request.json());
    await held;
    if (refuse) return json({ detail: "not now" }, 503);
    return json({ granted: [] });
  }
  if (path === "/runs/run/events")
    return eventStream((controller) => {
      const say = (seq: number, type: string, payload: object): void =>
        controller.enqueue(
          `id: ${seq}\ndata: ${JSON.stringify({ type, seq, ts: NOW, ...payload })}\n\n`,
        );
      say(1, "run.started", {
        run_id: "run",
        kind: "chat",
        protocol_version: 1,
      });
      say(2, "approval.required", {
        tool_call_id: "p",
        name: "plan_submit",
        args: {},
        summary: "plan_submit()",
        explanation: null,
        guard: "only you approve a plan",
      });
    });
  return undefined;
});
const ORIGIN = useDevServer();

let view: Bun.WebView;
const js = <T>(source: string): Promise<T> => view.evaluate<T>(source);
const until = (what: string, source: string): Promise<void> =>
  waitFor(what, async () => Boolean(await js(source)), 15_000, 30);

const ASKS = `[...document.querySelectorAll("section.heph-action")]`;
const press = (label: string): Promise<void> =>
  js(
    `${ASKS}[0].querySelectorAll("button").forEach((b) => { if (b.textContent.startsWith(${JSON.stringify(label)})) b.click(); })`,
  );
const underPlan = (): Promise<boolean> =>
  js(`!!${ASKS}[0].closest("[role=dialog]")`);

async function open(fullscreen: boolean, width = 1600): Promise<void> {
  await view.navigate(`${ORIGIN}/chat`);
  await js(
    `localStorage.setItem("heph.chat.viewer.v5", ${JSON.stringify(
      JSON.stringify({
        t: {
          panel: { open: true, tab: "plan", below: null },
          focused: "plan",
          fullscreen,
        },
      }),
    )})`,
  );
  await view.resize(width, 900);
  await view.navigate(`${ORIGIN}/chat/t`);
  await until("the ask", `${ASKS}.length > 0`);
  await until(
    "the plan",
    `document.querySelector("#viewport-plan h1")?.textContent === ${JSON.stringify(TITLE)}`,
  );
}

/** Through the tab's own menu, as the operator does it. */
async function toggleFullscreen(): Promise<void> {
  await js(`document.querySelector('[aria-label="Panel actions"]').click()`);
  await until("the menu", `!!document.querySelector("[role=menuitem]")`);
  await js(
    `[...document.querySelectorAll("[role=menuitem]")].find((b) => /full screen/i.test(b.textContent)).click()`,
  );
  await Bun.sleep(400);
}

beforeAll(() => {
  view = new Bun.WebView({ headless: true, width: 1600, height: 900 });
});
beforeEach(() => {
  decided = [];
});
afterAll(() => view.close());

test("beside the chat, the composer's slot asks and names the plan", async () => {
  await open(false);
  expect(await js<number>(`${ASKS}.length`)).toBe(1);
  expect(await underPlan()).toBe(false);
  const text = await js<string>(`${ASKS}[0].innerText`);
  expect(text).toContain(TITLE);
  expect(text).not.toMatch(/untitled|\d+ steps?/i);
}, 60_000);

test.each([
  ["full screen", true, 1600],
  ["a narrow window", false, 700],
] as const)(
  "in %s, the ask is under the plan and answers it",
  async (_, fullscreen, width) => {
    await open(fullscreen, width);
    expect(await js<number>(`${ASKS}.length`)).toBe(1);
    expect(await underPlan()).toBe(true);
    await press("Approve");
    await waitFor("the answer", async () => decided.length > 0, 5000, 30);
    expect(decided).toEqual([
      {
        decisions: [{ tool_call_id: "p", approved: true, scope: "once" }],
        answers: [],
      },
    ]);
  },
  60_000,
);

test("once answered, no other answer can be shown while it is on its way", async () => {
  const release = Promise.withResolvers<void>();
  held = release.promise;
  await open(false);
  await press("Approve");
  await waitFor("the answer", async () => decided.length > 0, 5000, 30);
  await toggleFullscreen();
  await press("Reject");
  await view.press("n");
  const text = await js<string>(`${ASKS}[0].innerText`);
  expect(text).toMatch(/approved/i);
  expect(text).not.toMatch(/denied/i);
  release.resolve();
  held = Promise.resolve();
  await until("the ask to go", `${ASKS}.length === 0`);
  expect(decided).toHaveLength(1);
}, 60_000);

test("a request for changes keeps its words when the panel goes full screen", async () => {
  await open(false);
  await press("Request changes");
  const field = `${ASKS}[0].querySelector("textarea")`;
  await until("the note", `!!${field}`);
  await js(`(() => {
    const field = ${field};
    field.value = "Keep the old table";
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);
  await Bun.sleep(100);
  await toggleFullscreen();
  expect(await js<number>(`${ASKS}.length`)).toBe(1);
  expect(await underPlan()).toBe(true);
  expect(await js<string>(`${field}?.value`)).toBe("Keep the old table");
  await toggleFullscreen();
  expect(await underPlan()).toBe(false);
  expect(await js<string>(`${field}?.value`)).toBe("Keep the old table");
}, 60_000);

test("a request for changes that fails to send keeps its words, even if the ask moved", async () => {
  const release = Promise.withResolvers<void>();
  held = release.promise;
  refuse = true;
  await open(true);
  await press("Request changes");
  const field = `${ASKS}[0].querySelector("textarea")`;
  await until("the note", `!!${field}`);
  await js(`(() => {
    const field = ${field};
    field.value = "Keep the old table";
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);
  await Bun.sleep(100);
  await js(
    `[...${ASKS}[0].querySelectorAll("button")].find((b) => /revise/i.test(b.textContent)).click()`,
  );
  await waitFor(
    "the note to be sent",
    async () => decided.length > 0,
    5000,
    30,
  );
  await toggleFullscreen();
  release.resolve();
  await Bun.sleep(400);
  held = Promise.resolve();
  refuse = false;
  expect(await js<string>(`${field}?.value`)).toBe("Keep the old table");
}, 60_000);

test("leaving full screen under reduced motion settles in one pass", async () => {
  await open(true);
  // What `prefers-reduced-motion` puts on every element (motion-registers.css).
  await js(`(() => {
    const style = document.createElement("style");
    style.textContent = "*, *::before, *::after { transition-duration: 0.01ms !important; }";
    document.head.append(style);
    globalThis.__loops = 0;
    addEventListener("error", (e) => { if (e.message.includes("ResizeObserver")) __loops++; });
  })()`);
  for (let i = 0; i < 3; i++) await toggleFullscreen();
  expect(await js<number>("__loops")).toBe(0);
}, 60_000);

test("a section too short to reach the top is still the one marked", async () => {
  await open(true);
  await js(
    `[...document.querySelectorAll('nav[aria-label="Plan sections"] button')].find((b) => b.textContent === "Approach").click()`,
  );
  await Bun.sleep(200);
  expect(
    await js<string>(
      `document.querySelector('nav[aria-label="Plan sections"] [aria-current]').textContent`,
    ),
  ).toBe("Approach");
}, 60_000);

test("the resize handle leaves the transcript's scrollbar to scroll", async () => {
  await open(false);
  // The panel lies over everything until it has finished opening.
  await Bun.sleep(1000);
  const [before, after] = await js<[boolean, boolean]>(`(() => {
    const handle = document.querySelector('[aria-label="Resize side panel"]');
    const { left, right, top, height } = handle.getBoundingClientRect();
    const lands = (x) => document.elementFromPoint(x, top + height / 2) === handle;
    return [lands(left - 2), lands(right + 4)];
  })()`);
  expect({ before, after }).toEqual({ before: false, after: true });
}, 60_000);

test("the steps are part of the plan's text, formatted and numbered", async () => {
  await open(false);
  const steps = `[...document.querySelectorAll("#viewport-plan ol > li")]`;
  expect(await js<string[]>(`${steps}.map((li) => li.textContent)`)).toEqual([
    "Add the queue",
    "Move every order",
  ]);
  const size = (selector: string): Promise<string> =>
    js(`getComputedStyle(document.querySelector("${selector}")).fontSize`);
  expect(await size("#viewport-plan ol > li")).toBe(
    await size("#viewport-plan p"),
  );
}, 60_000);
