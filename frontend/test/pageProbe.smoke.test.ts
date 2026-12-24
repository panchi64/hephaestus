/** What the page walk's checks catch and what they let through, on small pages of their own.
 *  Excluded from `bun run test`; `bun run test:smoke` runs it. */
import { afterAll, beforeAll, expect, test } from "bun:test";
import {
  brokenConsole,
  brokenLayout,
  failedReads,
  inPage,
} from "./pageProbe";

let view: Bun.WebView;
beforeAll(() => {
  view = new Bun.WebView({ headless: true, width: 420, height: 600 });
});
afterAll(() => view.close());

const show = (body: string): Promise<void> =>
  view.navigate(
    `data:text/html,${encodeURIComponent(`<!doctype html><style>* { margin: 0; box-sizing: border-box } button, input { width: 100px; height: 30px }</style><main>${body}</main>`)}`,
  );

const RETRY = `<div data-read="error">Couldn't load it: refused <button>Retry</button></div>`;

test.each([
  ["an error with Retry", RETRY, []],
  ["an error alone", `<div data-read="error">refused</div>`, ["no error with"]],
  [
    "an error without the reason",
    `<div data-read="error">Couldn't load it <button>Retry</button></div>`,
    ["Couldn't load it Retry"],
  ],
  ["a spinner", `<i data-read="loading">Loading</i>`, ["no error", "loading"]],
  ["an empty state", `${RETRY}<p data-read="empty">None</p>`, ["empty: None"]],
  ["a zero", `${RETRY}<p>Drafts <b>0</b></p>`, ["zero: Drafts 0"]],
  ["a measure starting with 0", `${RETRY}<b>0.5 s</b>`, []],
  ["a hidden spinner", `${RETRY}<i hidden data-read="loading">x</i>`, []],
])("a failed read shown as %s", async (_, body, expected) => {
  await show(body);
  const details = (await inPage(view, failedReads, "main", "refused")).map(
    ({ detail }) => detail,
  );
  expect(details).toHaveLength(expected.length);
  for (const [i, start] of expected.entries())
    expect(details[i]).toStartWith(start);
});

const strips = (first: number, second: number): string =>
  `<div style="display: flex; align-items: start"><p data-strip style="height: ${first}px">A</p><p data-strip style="height: ${second}px">B</p></div>`;

test.each([
  ["strips that meet", 900, strips(48, 48), []],
  ["strips that don't", 900, strips(48, 52), ["strips out of line"]],
  ["strips that don't, on a phone", 420, strips(48, 52), []],
  [
    "a dialog's own strip",
    900,
    `${strips(48, 48)}<div role="dialog"><p data-strip>C</p></div>`,
    [],
  ],
  [
    "one primary button",
    900,
    `<button data-primary>A</button><button>B</button><button data-primary hidden>C</button>`,
    [],
  ],
  [
    "two primary buttons",
    900,
    `<button data-primary>A</button><button data-primary>B</button>`,
    ["two primary buttons"],
  ],
])("a console with %s", async (_, width, body, expected) => {
  await view.resize(width, 600);
  await show(body);
  const checks = (await inPage(view, brokenConsole, "main")).map(
    ({ check }) => check,
  );
  await view.resize(420, 600);
  expect<string[]>(checks).toEqual(expected);
});

test.each([
  ["side by side", `<button>A</button><button>B</button>`, []],
  [
    "one pushed onto the other",
    `<button>A</button><button style="margin-left: -40px">B</button>`,
    ["overlap"],
  ],
  [
    "a clear button in its field",
    `<div style="position: relative; width: 100px"><input><button style="position: absolute; right: 0; width: 20px">x</button></div>`,
    [],
  ],
  [
    "a menu over the page",
    `<button>A</button><div style="position: fixed; top: 0; left: 0"><button>B</button></div>`,
    [],
  ],
  [
    "one scrolled out of sight under the other",
    `<div style="height: 30px; overflow: hidden"><button style="display: block">A</button><button>B</button></div><button>C</button>`,
    [],
  ],
  [
    "one past the window's edge",
    `<div style="overflow: hidden"><button style="margin-left: 380px">A</button></div>`,
    ["sideways scroll"],
  ],
  [
    "a list wider than its box",
    `<div style="overflow-y: auto; height: 90px"><p style="width: 600px">A</p></div>`,
    ["sideways scroll"],
  ],
  [
    "its current row in view",
    `<nav style="height: 60px; overflow: hidden auto"><button aria-current="true">A</button></nav>`,
    [],
  ],
  [
    "its current row below the fold of its list",
    `<nav style="height: 60px; overflow: hidden auto"><p style="height: 90px"></p><button aria-current="true">A</button></nav>`,
    ["current row out of view"],
  ],
  [
    "a table that scrolls on purpose",
    `<div class="overflow-x-auto" style="overflow-x: auto"><p style="width: 600px">A</p></div>`,
    [],
  ],
])("a layout with %s", async (_, body, expected) => {
  await show(body);
  const checks = (await inPage(view, brokenLayout, "main")).map(
    ({ check }) => check,
  );
  expect<string[]>(checks).toEqual(expected);
});
