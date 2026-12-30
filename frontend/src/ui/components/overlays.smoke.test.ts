// Real focus, key events and router, none of which exist in `bun test`; the page is
// `__fixtures__/overlays.tsx`. Run with `bun run test:smoke`, not `bun run test`.
import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  expect,
  test,
} from "bun:test";
import { join } from "node:path";
import tailwind from "bun-plugin-tailwind";
import { waitFor } from "../../../test/devServer";
import fonts from "../../../tooling/plugins/fonts";
import { solidJsx } from "../../../tooling/solidJsx";

let server: ReturnType<typeof Bun.serve> | undefined;
let view: Bun.WebView;

beforeAll(async () => {
  const built = await Bun.build({
    entrypoints: [join(import.meta.dir, "__fixtures__/overlays.tsx")],
    target: "browser",
    conditions: ["browser", "development"],
    define: { "process.env.NODE_ENV": JSON.stringify("development") },
    plugins: [solidJsx("dom", { dev: true }), fonts, tailwind],
  });
  const asset = (ext: string) =>
    built.outputs.find((output) => output.path.endsWith(ext));
  const script = asset(".js");
  const styles = asset(".css");
  server = Bun.serve({
    port: 0,
    fetch(request) {
      const { pathname } = new URL(request.url);
      if (pathname === "/probe.js") return new Response(script);
      if (pathname === "/probe.css") return new Response(styles);
      return new Response(
        `<!doctype html><html data-theme="phosphor"><head><link rel="stylesheet" href="/probe.css"></head><body><div id="app"></div><script type="module" src="/probe.js"></script></body></html>`,
        { headers: { "content-type": "text/html" } },
      );
    },
  });
  view = new Bun.WebView({ headless: true, width: 1440, height: 900 });
}, 60_000);

afterAll(() => {
  view?.close();
  void server?.stop(true);
});

beforeEach(async () => {
  await view.navigate(`http://127.0.0.1:${server?.port}/`);
  await until("the page to mount", "!!window.probe");
}, 30_000);

afterEach(async () => {
  const reported = await js<{ code: string }[]>(
    "window.__SOLID_DIAGNOSTIC_STACKS__",
  );
  expect(reported).toEqual([]);
});

const js = <T>(source: string): Promise<T> => view.evaluate<T>(source);
const until = (what: string, source: string): Promise<void> =>
  waitFor(what, async () => Boolean(await js(source)), 5_000);
const log = (): Promise<string[]> => js("window.probeLog");
const focused = (): Promise<string> =>
  js(
    "document.activeElement.id || document.activeElement.textContent.trim() || document.activeElement.tagName",
  );
const dialogs = (): Promise<string[]> =>
  js(
    `[...document.querySelectorAll('[role="dialog"]')].map((d) => d.querySelector('header')?.textContent ?? 'settings')`,
  );
/** WebKit applies `autofocus` a frame after the field is inserted, over any focus a script
 *  set meanwhile, so a test that then moves focus waits for that too. */
async function formFocused(): Promise<void> {
  await until("focus", "document.activeElement.id === 'modal-name'");
  await Bun.sleep(150);
}
/** Presses a button by its words, inside the topmost dialog. */
const pressButton = (label: string): Promise<unknown> =>
  js(
    `[...[...document.querySelectorAll('[role="dialog"]')].at(-1).querySelectorAll('button')].find((b) => b.textContent.trim() === ${JSON.stringify(label)}).click()`,
  );
/** Sends a keydown to the focused element. `view.press` turns a bare Enter or Tab into an
 *  editing command that raises none. */
const keydown = (key: "Enter" | "Tab", shiftKey = false): Promise<unknown> =>
  js(
    `document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: '${key}', shiftKey: ${shiftKey}, bubbles: true, cancelable: true }))`,
  );
const ASKING = `[...document.querySelectorAll('[role="dialog"] header')].some((h) => h.textContent === 'Discard your changes?')`;

async function openSettings(): Promise<void> {
  await js(
    "document.getElementById('open-settings').focus(), document.getElementById('open-settings').click()",
  );
  await until(
    "focus to enter the settings dialog",
    `document.activeElement.getAttribute('role') === 'dialog'`,
  );
}

test("an empty list says so once per opening, and closes as its action runs", async () => {
  await js(`document.querySelector('[aria-label="Nothing to pick"]').click()`);
  const action = `[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Add one')`;
  await until("the action", action);
  await js(`${action}.click()`);
  await until("the list to close", `!${action}`);
  expect(await log()).toEqual(["opened:false", "add-one"]);
}, 30_000);

test("Escape closes the confirmation, then the settings behind it, and never the page", async () => {
  await openSettings();
  await js(
    "document.getElementById('pane-delete').focus(), document.getElementById('pane-delete').click()",
  );
  await until(
    "the question",
    "document.activeElement.textContent === 'Cancel'",
  );
  await view.press("Escape");
  await until("the answer", "window.probeLog.length === 1");
  expect(await log()).toEqual(["delete:false"]);
  expect(await focused()).toBe("pane-delete");
  expect(await js<string>("location.search")).toBe("?settings=models");

  await view.press("Escape");
  await until("settings to close", "location.search === ''");
  await until(
    "focus to return",
    "document.activeElement.id === 'open-settings'",
  );
  expect(await log()).toEqual(["delete:false"]);

  await view.press("Escape");
  expect(await log()).toEqual(["delete:false", "page-escape"]);
}, 30_000);

test("Escape closes a menu inside a dialog alone", async () => {
  await openSettings();
  await js(`document.querySelector('[aria-label="Level"]').click()`);
  await until("the list", `!!document.querySelector('[role="listbox"]')`);
  await view.press("Escape");
  await until("no list", `!document.querySelector('[role="listbox"]')`);
  expect(await js<string>("location.search")).toBe("?settings=models");
  expect(await log()).toEqual([]);
}, 30_000);

test("the keyboard confirms a plain question, but not a destructive one", async () => {
  await openSettings();
  await js("document.getElementById('pane-restart').click()");
  await until(
    "the question",
    "document.activeElement.textContent === 'Restart' && document.activeElement.id === ''",
  );
  await view.press("Enter", { modifiers: ["Meta"] });
  await until("the answer", "window.probeLog.length === 1");
  await js("document.getElementById('pane-delete').click()");
  await until(
    "the question",
    "document.activeElement.textContent === 'Cancel'",
  );
  await view.press("Enter", { modifiers: ["Meta"] });
  expect(await log()).toEqual(["restart:true"]);
  await view.press("Space");
  await until("the answer", "window.probeLog.length === 2");
  expect(await log()).toEqual(["restart:true", "delete:false"]);
}, 30_000);

test("a dirty dialog asks before Escape, the backdrop or the X closes it", async () => {
  // Some browsers count their own frame in the view's height, so the page may be shorter.
  const foot = await js<number>("window.innerHeight - 20");
  const ways: (() => Promise<unknown>)[] = [
    () => view.press("Escape"),
    () => view.click(20, foot),
    () => js(`document.querySelector('[aria-label="Close"]').click()`),
  ];
  for (const close of ways) {
    await js("window.probe.modal(true, true)");
    await formFocused();
    await close();
    await until("the question", ASKING);
    await pressButton("Keep editing");
    await until("the form again", `!(${ASKING})`);
    expect(await dialogs()).toEqual(["A form"]);
    expect(await log()).toEqual([]);

    await close();
    await until("the question", ASKING);
    await pressButton("Discard");
    await until("the form to close", "window.probeLog.length === 1");
    expect(await log()).toEqual(["modal-closed"]);
    await js("window.probeLog.length = 0");
  }

  await js("window.probe.modal(true, false)");
  await formFocused();
  await view.press("Escape");
  await until("the form to close", "window.probeLog.length === 1");
}, 60_000);

test("a drag that starts inside a dialog and ends on the backdrop leaves it open", async () => {
  await js("window.probe.modal(true)");
  await formFocused();
  // What a browser sends for such a drag: the click goes to the common ancestor.
  const drag = (from: string) =>
    js(`(() => {
      const backdrop = document.querySelector('[role="dialog"]').parentElement;
      ${from}.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
      backdrop.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    })()`);
  await drag("document.getElementById('modal-name')");
  expect(await log()).toEqual([]);
  await drag("backdrop");
  expect(await log()).toEqual(["modal-closed"]);
}, 30_000);

test("a click on the backdrop of a dialog under another does nothing", async () => {
  await js("window.probe.modal(true)");
  await formFocused();
  await js(
    `void (window.lower = document.querySelector('[role="dialog"]').parentElement)`,
  );
  await js("window.probe.ask()");
  await until(
    "the question",
    "document.activeElement.textContent === 'Cancel'",
  );
  await js("window.lower.click()");
  expect(await log()).toEqual([]);
  await view.press("Escape");
  await until("the answer", "window.probeLog.length === 1");
  expect(await log()).toEqual(["asked:false"]);
  await js("window.lower.click()");
  expect(await log()).toEqual(["asked:false", "modal-closed"]);
}, 30_000);

test("unsaved edits hold the tab open, and saving them lets it go", async () => {
  const unload = () =>
    js<boolean>(
      "!window.dispatchEvent(new Event('beforeunload', { cancelable: true }))",
    );
  expect(await unload()).toBe(false);
  await js("window.probe.pageDirty(true)");
  expect(await unload()).toBe(true);
  await js("window.probe.pageDirty(false)");
  expect(await unload()).toBe(false);
}, 30_000);

test("Back asks a dirty page by where it leads: settings no, another page yes", async () => {
  await js("window.probe.go('/elsewhere')");
  await until("the other page", "!!document.getElementById('elsewhere')");
  await js("window.probe.go('/')");
  await until("the page", "!!document.getElementById('open-settings')");
  await js("window.probe.pageDirty(true)");
  await openSettings();
  await js("history.back()");
  await until("settings to close", "location.search === ''");
  await Bun.sleep(200);
  expect(await js(ASKING)).toBe(false);

  await js("history.back()");
  await until("the question", ASKING);
  await pressButton("Keep editing");
  await until("the page again", "location.pathname === '/'");
  await js("history.back()");
  await until("the question", ASKING);
  await pressButton("Discard");
  await until("the other page", "!!document.getElementById('elsewhere')");
}, 30_000);

test("a dialog that isn't dismissible ignores Escape and the backdrop", async () => {
  await js("window.probe.modal(true, false, false)");
  await formFocused();
  await view.press("Escape");
  await view.click(20, 880);
  expect(await dialogs()).toEqual(["A form"]);
  expect(await log()).toEqual([]);
  expect(await js(`!document.querySelector('[aria-label="Close"]')`)).toBe(
    true,
  );
}, 30_000);

test("a page key does nothing under a dialog, unless the dialog holds what it acts on", async () => {
  const press = (key: string, more = "") =>
    js(
      `document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '${key}', bubbles: true, cancelable: true${more} }))`,
    );
  // `mod` is ⌘ on macOS and Ctrl elsewhere.
  const chord = async () => {
    await press("b", ", metaKey: true");
    await press("b", ", ctrlKey: true");
  };
  await press("?");
  expect(await log()).toEqual(["page-key"]);

  await js("window.probe.modal(true)");
  await formFocused();
  await press("?");
  await chord();
  expect(await log()).toEqual(["page-key", "dialog-key"]);

  await js("window.probe.ask()");
  await until(
    "the question",
    "document.activeElement.textContent === 'Cancel'",
  );
  await chord();
  expect(await log()).toEqual(["page-key", "dialog-key"]);
}, 30_000);

test("a question goes once what it names may no longer be shown", async () => {
  await js("window.probe.ask()");
  await until(
    "the question",
    "document.activeElement.textContent === 'Cancel'",
  );
  await js("window.probe.lapse()");
  await until("the answer", "window.probeLog.length === 1");
  expect(await log()).toEqual(["asked:false"]);
  expect(await dialogs()).toEqual([]);
}, 30_000);

test("a field takes no typing while its form is saved, and has focus back after", async () => {
  await js("window.probe.modal(true)");
  await formFocused();
  await js("window.probe.saving(true)");
  expect(
    await js("document.getElementById('modal-name').matches(':disabled')"),
  ).toBe(true);
  // What a browser does itself, at a time of its own, once a focused field is disabled.
  await js("document.activeElement.blur()");
  await js("window.probe.saving(false)");
  await until("focus to return", "document.activeElement.id === 'modal-name'");
}, 30_000);

test("Enter submits from a field but not a textarea, and the chord from both", async () => {
  await js("window.probe.modal(true)");
  await formFocused();
  await keydown("Enter");
  expect(await log()).toEqual(["submit"]);
  await js("document.getElementById('modal-notes').focus()");
  await keydown("Enter");
  expect(await log()).toEqual(["submit"]);
  await view.press("Enter", { modifiers: ["Meta"] });
  expect(await log()).toEqual(["submit", "submit"]);
}, 30_000);

test("Tab stays in the dialog, and focus returns past the menu that opened it", async () => {
  await js(
    "(() => { const t = document.getElementById('menu-trigger').closest('button'); t.focus(); t.click(); })()",
  );
  await until("the menu", `!!document.querySelector('[role="menuitem"]')`);
  await js(
    `(() => { const i = document.querySelector('[role="menuitem"]'); i.focus(); i.click(); })()`,
  );
  await formFocused();
  await js("document.getElementById('modal-done').focus()");
  await keydown("Tab");
  expect(await js(`document.activeElement.getAttribute('aria-label')`)).toBe(
    "Close",
  );
  await keydown("Tab", true);
  expect(await focused()).toBe("modal-done");
  await view.press("Escape");
  await until(
    "focus to return",
    "document.activeElement === document.getElementById('menu-trigger').closest('button')",
  );
}, 30_000);

test("unsaved edits on a page stop Back, a navigation and the back button, but not settings", async () => {
  await js("window.probe.pageDirty(true)");
  await openSettings();
  await view.press("Escape");
  await until("settings to close", "location.search === ''");
  expect(await js(ASKING)).toBe(false);

  await js(
    "[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Back').click()",
  );
  await until("the question", ASKING);
  await pressButton("Keep editing");
  await until("the page", `!(${ASKING})`);
  expect(await log()).toEqual([]);

  await js("window.probe.go('/elsewhere')");
  await until("the question", ASKING);
  await pressButton("Keep editing");
  await until("the page", `!(${ASKING})`);
  expect(await js<string>("location.pathname")).toBe("/");

  await js(
    "[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Back').click()",
  );
  await until("the question", ASKING);
  await pressButton("Discard");
  await until("the other page", "!!document.getElementById('elsewhere')");
  expect(await js(ASKING)).toBe(false);
}, 30_000);

test("unsaved edits in a settings pane stop the dialog closing and a section switch", async () => {
  await openSettings();
  await js("window.probe.paneDirty(true)");
  await view.press("Escape");
  await until("the question", ASKING);
  await pressButton("Keep editing");
  await until("the pane", `!(${ASKING})`);
  expect(await js<string>("location.search")).toBe("?settings=models");

  await js("history.back()");
  await until("the question", ASKING);
  await pressButton("Keep editing");
  await until("the pane", `!(${ASKING})`);
  expect(await js<string>("location.search")).toBe("?settings=models");

  await js("window.probe.go('/?settings=agents')");
  await until("the question", ASKING);
  await pressButton("Discard");
  await until("the section", "location.search === '?settings=agents'");
}, 30_000);

test("a disabled button with a reason can be focused, says why, and does nothing", async () => {
  const why = "document.getElementById('why')";
  await js(`${why}.focus(), ${why}.click()`);
  expect(await focused()).toBe("why");
  expect(await log()).toEqual([]);
  expect(await js(`${why}.getAttribute('aria-disabled')`)).toBe("true");
  expect(
    await js(
      `document.getElementById(${why}.getAttribute('aria-describedby')).textContent`,
    ),
  ).toBe("Pick a model first.");
  await js(`${why}.dispatchEvent(new MouseEvent('mouseenter'))`);
  await until(
    "the tip",
    `document.querySelector('[role="tooltip"]')?.textContent === 'Pick a model first.'`,
  );
}, 30_000);

test("a diff bar is as wide as its numbers, which take its place without moving anything", async () => {
  const read = () =>
    js<
      { bar: number; numbers: number; left: number; shows: string }[]
    >(`[...document.querySelectorAll('#diffs [data-diff-bar]')].map((el) => {
      const [numbers, bar] = [...el.children];
      const width = (e) => Math.round(e.getBoundingClientRect().width * 10) / 10;
      return { bar: width(bar), numbers: width(numbers), left: el.getBoundingClientRect().left,
        shows: [numbers, bar].filter((e) => getComputedStyle(e).visibility === 'visible').map((e) => e === bar ? 'bar' : 'numbers').join() };
    })`);
  const rest = await read();
  // A machine with no pointer, such as a headless one on Linux, gets the numbers at rest.
  const atRest = (await js<boolean>("matchMedia('(hover: none)').matches"))
    ? "numbers"
    : "bar";
  // The one with nothing to show is not drawn.
  expect(rest).toHaveLength(3);
  for (const each of rest) {
    expect(each.bar).toBe(each.numbers);
    expect(each.shows).toBe(atRest);
  }
  const sides = await js<number[]>(
    `[...document.querySelectorAll('#diffs [data-diff-bar]')[1].children[1].children].map((e) => e.getBoundingClientRect().width)`,
  );
  expect(sides[0]).toBeGreaterThanOrEqual(2);
  expect(sides[1]).toBeGreaterThan(sides[0]!);

  await js(
    "document.getElementById('diff-button').focus({ focusVisible: true })",
  );
  const [focused, other] = await read();
  expect(focused).toEqual({ ...rest[0]!, shows: "numbers" });
  expect(other).toEqual(rest[1]!);
}, 30_000);

test("text truncates and cells never overlap", async () => {
  const [subject, preview] = await js<{ top: number; clipped: boolean }[]>(
    `[...document.querySelectorAll('#stacked > *')].map((el) => ({ top: el.getBoundingClientRect().top, clipped: el.scrollWidth > el.clientWidth && el.clientWidth <= 160 }))`,
  );
  expect(subject?.clipped).toBe(true);
  expect(preview?.clipped).toBe(true);
  expect(preview!.top).toBeGreaterThan(subject!.top);

  const cells = (id: string) =>
    js<{ text: string; left: number; right: number }[]>(
      `[...document.querySelectorAll('#${id} :is(.heph-status-cell, .heph-send)')].map((el) => { const r = el.getBoundingClientRect(); return { text: el.textContent, left: Math.round(r.left), right: Math.round(r.right) }; })`,
    );
  for (const id of ["strip-wide", "strip-tight"]) {
    const row = await cells(id);
    expect(row).toHaveLength(8);
    row.slice(1).forEach((cell, i) => {
      expect(cell.left).toBeGreaterThanOrEqual(row[i]!.right);
    });
  }
  // The model id gives way before its neighbours lose a letter.
  const [model] = await cells("strip-wide");
  expect(model!.right - model!.left).toBeLessThan(200);
  expect(
    await js(
      `[...document.querySelectorAll('#strip-wide .heph-status-cell .truncate')].filter((el) => el.scrollWidth > el.clientWidth).map((el) => el.textContent.trim().slice(0, 8))`,
    ),
  ).toEqual(["a-model-"]);

  const rail = await js<{ title: number; readout: number; end: number }>(
    `(() => { const q = (s) => document.querySelector('#rail ' + s).getBoundingClientRect(); return { title: q('.heph-rail-title').right, readout: q('.heph-rail-readout').left, end: q('.heph-rail-readout').right - document.getElementById('rail').getBoundingClientRect().right }; })()`,
  );
  expect(rail.readout).toBeGreaterThanOrEqual(rail.title);
  expect(rail.end).toBeLessThanOrEqual(0);
}, 30_000);
