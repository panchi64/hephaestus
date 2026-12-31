/** The accent that says a message invokes a command, in the real app: while it is typed, and
 *  on the message once sent. `commands/rank.test.ts` holds which text names one. */
import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  expect,
  test,
} from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";
import {
  EMPTY_WORKSPACE,
  json,
  OPENING,
  useStandInBackend,
} from "../../../test/standInBackend";

const NOW = new Date().toISOString();
const sent = (id: string, content: string, command: string | null) => ({
  id,
  role: "user",
  content,
  command,
  tools: [],
  created_at: NOW,
});
const row = {
  id: "t",
  title: "Reviews",
  private: false,
  created_at: NOW,
  updated_at: NOW,
  message_count: 2,
  preview: null,
  model: null,
};
let catalog: PromiseWithResolvers<void>;
useStandInBackend({ ...OPENING, ...EMPTY_WORKSPACE }, async (pathname) => {
  if (pathname === "/conversations") return json([row]);
  if (pathname === "/conversations/t/subagents")
    return json({ subagents: [], latest_run_id: null });
  if (pathname === "/conversations/t")
    return json({
      ...row,
      messages: [
        sent("u1", "/reviewer the auth path", "reviewer"),
        sent("u2", "/etc/hosts looks wrong", null),
      ],
      context: null,
      permission_level: "auto",
      active_run: null,
    });
  if (pathname === "/commands") {
    await catalog.promise;
    return json({
      groups: [{ id: "agent", label: "Sub-agents", order: 0 }],
      commands: [
        {
          name: "reviewer",
          qualifiedName: "agent:reviewer",
          group: "agent",
          title: "Reviewer",
          description: "Reads work already done.",
          argumentHint: "the brief",
          kind: "prompt",
          actionId: null,
          actionArgument: null,
          shadowedBy: null,
        },
      ],
    });
  }
  return undefined;
});
const ORIGIN = useDevServer();

let view: Bun.WebView;
const js = <T>(source: string): Promise<T> => view.evaluate<T>(source);
const until = (what: string, source: string): Promise<void> =>
  waitFor(what, async () => Boolean(await js(source)), 15_000, 30);
/** The text of every token in `scope`, and whether it is accented. */
const tokens = (scope: string): Promise<[string, boolean][]> =>
  js(
    `[...document.querySelectorAll(${JSON.stringify(`${scope} .heph-tok`)})].map((el) => [el.textContent, "invoked" in el.dataset])`,
  );
const write = (text: string): Promise<void> =>
  js(`(() => {
    const field = document.querySelector(".heph-composer textarea");
    field.focus();
    field.value = ${JSON.stringify(text)};
    field.setSelectionRange(field.value.length, field.value.length);
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);
const MENU = `document.querySelector("#composer-menu")`;

beforeAll(() => {
  view = new Bun.WebView({ headless: true, width: 1300, height: 900 });
});
beforeEach(async () => {
  catalog = Promise.withResolvers();
  await view.navigate(`${ORIGIN}/chat/t`);
  await until("the thread", `!!document.querySelector("main .heph-prose")`);
});
afterEach(async () => {
  expect(await js("globalThis.__SOLID_DIAGNOSTIC_STACKS__")).toEqual([]);
});
afterAll(() => view.close());

test("a sent command is accented, and a message that opens with a path isn't", async () => {
  await until(
    "the accent",
    `!!document.querySelector("main .heph-prose .heph-tok")`,
  );
  expect(await tokens("main .heph-prose")).toEqual([["/reviewer", true]]);
  expect(
    await js<string>(
      `document.querySelector("main .heph-prose:has(.heph-tok)").textContent.trim()`,
    ),
  ).toBe("/reviewer the auth path");
}, 60_000);

test("the menu says it is loading, and a typed name is accented once it is a command's", async () => {
  await write("/");
  await until("the menu", `${MENU}?.textContent.includes("Loading")`);
  catalog.resolve();
  await until("the rows", `${MENU}?.textContent.includes("reviewer")`);

  await write("/rev");
  expect(await tokens(".heph-composer")).toEqual([["/rev", false]]);
  await write("/reviewer the auth path");
  await until(
    "the accent",
    `!!document.querySelector(".heph-composer [data-invoked]")`,
  );
  expect(await tokens(".heph-composer")).toEqual([["/reviewer", true]]);
  // The highlight moves no letter, or the text would leave the field's caret behind.
  const [slash, rest, plainSlash, plainRest] = await js<number[]>(`(() => {
    const layer = document.querySelector(".heph-composer [data-invoked]").parentElement;
    const at = (root) => {
      const texts = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      const range = document.createRange();
      const left = [];
      while (texts.nextNode()) {
        range.selectNodeContents(texts.currentNode);
        if (range.toString().trim()) left.push(range.getBoundingClientRect().left);
      }
      return [left[0], left.at(-1)];
    };
    const plain = layer.cloneNode(true);
    plain.querySelectorAll("[class]").forEach((el) => el.removeAttribute("class"));
    layer.after(plain);
    const all = [...at(layer), ...at(plain)];
    plain.remove();
    return all;
  })()`);
  expect(slash).toBeCloseTo(plainSlash, 1);
  expect(rest).toBeCloseTo(plainRest, 1);
  // The same name on a later line is only text.
  await write("Ask it:\n/reviewer");
  await until(
    "no accent",
    `!document.querySelector(".heph-composer [data-invoked]")`,
  );
}, 60_000);
