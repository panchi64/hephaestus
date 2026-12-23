/**
 * The thread list arriving in the real rail: what plays, in what order, and what stays
 * still. `railArrivals.test.ts` holds the rules; this holds that the rail follows them.
 */
import { afterAll, beforeAll, expect, test } from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";
import {
  EMPTY_WORKSPACE,
  eventStream,
  json,
  OPENING,
  useStandInBackend,
} from "../../../test/standInBackend";

const NOW = new Date().toISOString();
const thread = (id: string, over: object = {}) => ({
  id,
  title: `Thread ${id}`,
  private: false,
  created_at: NOW,
  updated_at: NOW,
  message_count: 1,
  preview: null,
  model: null,
  ...over,
});

let listed = [
  thread("a", { activity: "running" }),
  ...["b", "c", "d"].map((id) => thread(id)),
];
let open = false;
let reads = 0;
const release = Promise.withResolvers<void>();

let version = 0;
let changes: ReadableStreamDefaultController<string> | undefined;
/** Tells the page the list changed, as the backend does on connect and on every change. */
const announce = (): void =>
  changes?.enqueue(`event: threads\ndata: {"version":${++version}}\n\n`);
const relist = (next: typeof listed): void => {
  listed = next;
  announce();
};

useStandInBackend(
  { ...OPENING, ...EMPTY_WORKSPACE },
  async (pathname, request) => {
    if (pathname === "/private/lock" && request.method === "POST") open = false;
    if (pathname.startsWith("/private/"))
      return json({
        pin_set: true,
        unlocked: open,
        relock_at: null,
        relock_minutes: 15,
      });
    if (pathname === "/notifications/stream")
      return eventStream((controller) => {
        changes = controller;
        announce();
      });
    if (pathname !== "/conversations") return undefined;
    await release.promise;
    reads++;
    return json([...listed, ...(open ? [thread("p", { private: true })] : [])]);
  },
);
const ORIGIN = useDevServer();

let view: Bun.WebView;
const js = <T>(source: string): Promise<T> => view.evaluate<T>(source);
const until = (what: string, source: string): Promise<void> =>
  waitFor(what, async () => Boolean(await js(source)), 20_000, 20);
const ROWS = "[...document.querySelectorAll('aside [data-row-id]')]";
const rows = (): Promise<string[]> =>
  js(`${ROWS}.map((el) => el.dataset.rowId)`);
const listing = (what: string, ids: string): Promise<void> =>
  waitFor(what, async () => (await rows()).join("") === ids, 10_000, 20);
const press = (label: string): Promise<void> =>
  js(
    `void [...document.querySelectorAll('aside button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent.trim()) === ${JSON.stringify(label)}).click()`,
  );

/** What has been marked as arriving since the last call, as `[key, how, start]`. */
async function played(): Promise<[string, string, number][]> {
  await Bun.sleep(100);
  return js("window.marks.splice(0)");
}

beforeAll(async () => {
  view = new Bun.WebView({ headless: true, width: 1440, height: 900 });
  await view.navigate(`${ORIGIN}/calendar`);
  await until(
    "the rail",
    "!!document.querySelector('aside [data-read=loading]')",
  );
  await js(`void (() => {
    window.marks = [];
    new MutationObserver((records) => {
      for (const { target } of records) if (target.dataset.arriving)
        window.marks.push([
          target.dataset.rowId ?? target.dataset.section,
          target.dataset.arriving,
          parseInt(target.style.getPropertyValue('--arrive-at')),
        ]);
    }).observe(document, { subtree: true, attributes: true, attributeFilter: ['data-arriving'] });
  })()`);
}, 120_000);

afterAll(async () => {
  const reported = await js("globalThis.__SOLID_DIAGNOSTIC_STACKS__");
  view.close();
  expect(reported).toEqual([]);
});

test("the first list plays top to bottom, moving nothing and taking clicks", async () => {
  const places = `${ROWS}.map((el) => el.offsetTop).join()`;
  const underLastTitle = `(() => {
    const { left, top } = ${ROWS}.at(-1).querySelector('.heph-rail-title').getBoundingClientRect();
    return document.elementFromPoint(left + 4, top + 8)?.closest('[data-row-id]')?.dataset.rowId;
  })()`;
  release.resolve();
  await until("the first mark", "window.marks.length > 0");
  const [during, hit] = await js<[string, string]>(
    `[${places}, ${underLastTitle}]`,
  );
  expect(hit).toBe("d");
  const marks = await played();
  expect(marks.map(([key, how]) => [key, how])).toEqual([
    ["recency:Today", "new"],
    ["a", "row"],
    ["b", "row"],
    ["c", "row"],
    ["d", "row"],
    ["private", "new"],
  ]);
  const starts = marks.map(([, , at]) => at);
  expect(starts).toEqual(starts.toSorted((x, y) => x - y));
  await until("it to land", "!document.querySelector('[data-arriving]')");
  expect(await js<string>(places)).toBe(during);
}, 30_000);

test("a re-read, a reorder and a page change play nothing", async () => {
  const before = reads;
  announce();
  await waitFor("a re-read", async () => reads > before, 8_000, 20);
  expect(await played()).toEqual([]);

  relist(["a", "d", "b", "c"].map((id) => listed.find((t) => t.id === id)!));
  await listing("the new order", "adbc");
  expect(await played()).toEqual([]);

  await js("void document.querySelector('aside a[href=\"/compare\"]').click()");
  await until("the other page", "location.pathname === '/compare'");
  expect(await played()).toEqual([]);
}, 30_000);

test("a search plays nothing, and neither does clearing it", async () => {
  const search = (text: string) =>
    js(`void (() => {
      const field = document.querySelector('[aria-label="Search threads"]');
      field.value = ${JSON.stringify(text)};
      field.dispatchEvent(new InputEvent("input", { bubbles: true }));
    })()`);
  await search("Thread b");
  await listing("the match", "b");
  await search("");
  await listing("the whole list", "adbc");
  expect(await played()).toEqual([]);
}, 30_000);

test("a new thread plays alone", async () => {
  relist([thread("e"), ...listed]);
  await listing("the thread", "eadbc");
  expect(await played()).toEqual([["e", "row", 0]]);
}, 30_000);

test("each unlock plays the private section alone, and locking plays nothing", async () => {
  for (let time = 0; time < 2; time++) {
    open = true;
    await press("Unlock");
    await listing("the private row", "eadbcp");
    expect(await played()).toEqual([
      ["private", "relit", 0],
      ["p", "row", 48],
    ]);
    await press("Lock private threads");
    await listing("the row to go", "eadbc");
    expect(await played()).toEqual([]);
  }
}, 30_000);
