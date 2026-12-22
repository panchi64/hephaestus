/**
 * Every page of the real app, opened once in a headless WebView while the backend refuses
 * every read. Each has to say so with the backend's reason and offer Retry, fit the window at three widths, and raise
 * no Solid diagnostic. The pages come from the route table and the settings sections, so a
 * new one is walked without being named here; what doesn't pass yet is in
 * `test/knownFailures.ts`.
 *
 * It also catches what no unit test can see: a module that fails to resolve, a bundler
 * plugin that stops emitting, a throw while mounting. Excluded from `bun run test`;
 * `bun run test:smoke` runs it.
 */
import { afterAll, beforeAll, expect, test } from "bun:test";
import { setPluginSwitches } from "~/lib/stores/builtinPlugins";
import { BUILTIN_PLUGINS } from "~/plugins/registry";
import { Router, type PagePath } from "~/routes";
import { useDevServer, waitFor } from "../../test/devServer";
import {
  GOES_ELSEWHERE,
  KNOWN_FAILURES,
  READS_NOTHING,
} from "../../test/knownFailures";
import {
  brokenLayout,
  failedReads,
  inPage,
  picture,
  type Finding,
} from "../../test/pageProbe";
import { json, OPENING, useStandInBackend } from "../../test/standInBackend";
import { allSections } from "./settings-dialog/sections";

const WIDTHS = [1440, 900, 420];
/** The page the settings dialog opens over, and the one the rail is looked at beside. */
const BACKDROP: PagePath = "/calendar";

/** What must answer for every page to be reachable: a plugin's pages need it switched on. */
const ANSWERED: Record<string, unknown> = {
  ...OPENING,
  "/plugins/builtin": BUILTIN_PLUGINS.map(({ name }) => ({
    name,
    title: name,
    description: "",
    enabled: true,
    contributions: {},
  })),
};

const REASON = "The backend refused this read.";
const refused = new Set<string>();
useStandInBackend(ANSWERED, (pathname) => {
  if (pathname in ANSWERED) return undefined;
  refused.add(pathname);
  return json({ detail: REASON }, 500);
});
const ORIGIN = useDevServer();

interface Page {
  name: string;
  path: string;
  /** The part of the screen that is this page's own. */
  region: string;
}

/** A route's patterns as addresses: an optional parameter both without a value and with one. */
function addresses(pattern: string | readonly string[]): string[] {
  if (typeof pattern !== "string") return pattern.flatMap(addresses);
  if (pattern.startsWith("*")) return ["/no-such-page"];
  const filled = pattern.replaceAll(/:\w+\??/g, "sample");
  return pattern.includes("?")
    ? [pattern.replaceAll(/\/:\w+\?/g, ""), filled]
    : [filled];
}

function allPages(): Page[] {
  setPluginSwitches(
    Object.fromEntries(BUILTIN_PLUGINS.map(({ name }) => [name, true])),
  );
  const at = (region: string) => (path: string) => ({
    name: path,
    path,
    region,
  });
  return [
    ...Router.routes.flatMap((route) =>
      "children" in route
        ? route.children.flatMap(({ path }) => addresses(path).map(at("main")))
        : addresses(route.path).map(at("main, body:not(:has(main))")),
    ),
    { name: "the rail", path: BACKDROP, region: "aside" },
    ...allSections().map(({ id }) => ({
      name: `settings: ${id}`,
      path: `${BACKDROP}?settings=${id}`,
      region: "[role=dialog]",
    })),
  ];
}

let view: Bun.WebView;
beforeAll(() => {
  view = new Bun.WebView({ headless: true, width: WIDTHS[0], height: 900 });
});
afterAll(() => view.close());

const known = new Set(
  KNOWN_FAILURES.flatMap(({ pages, check }) =>
    pages.map((page) => `${page}: ${check}`),
  ),
);
/** What is wrong, by `page: check`. */
const found = new Map<string, string[]>();

/** How long the whole walk may spend looking again, so a fault on every page still ends in a
 *  report. */
let patienceMs = 15_000;

/** Waits until the page has nothing left to load or move. */
async function holdStill(page: Page, at = ""): Promise<void> {
  let last = "";
  let same = 0;
  await waitFor(
    `${page.name} to hold still${at}`,
    async () => {
      const now = await inPage(view, picture, page.region);
      same = now && now === last ? same + 1 : 0;
      last = now;
      return same >= 10;
    },
    20_000,
    10,
  );
}

/** Notes what `look` finds. Something not in the known failures is looked at again, since a
 *  slow machine can pause a page mid-load for long enough to seem finished. */
async function note(
  page: Page,
  look: () => Promise<Finding[]>,
  at = "",
): Promise<void> {
  const started = Date.now();
  const limit = Math.min(patienceMs, 3_000);
  let findings: Map<string, string[]>;
  let again = false;
  do {
    findings = new Map();
    for (const { check, detail } of await look()) {
      const key = `${page.name}: ${check}${at}`;
      findings.set(key, [...(findings.get(key) ?? []), detail]);
    }
    again = [...findings.keys()].some((key) => !known.has(key));
    if (again) await Bun.sleep(50);
  } while (again && Date.now() - started < limit);
  if (again) patienceMs -= Date.now() - started;
  for (const [key, details] of findings) found.set(key, details);
}

test("every page opens, reports a failed read and fits the window", async () => {
  const pages = allPages();
  const refusedOn = new Map<string, Set<string>>();
  const elsewhere = new Set<string>();
  for (const page of pages) {
    refused.clear();
    await view.resize(WIDTHS[0], 900);
    await view.navigate(`${ORIGIN}${page.path}`);
    await holdStill(page);
    const landed = await view.evaluate<string>("location.pathname");
    const asked = new URL(page.path, ORIGIN).pathname;
    if (landed !== asked && pages.some(({ path }) => path === landed)) {
      elsewhere.add(page.name);
      continue;
    }
    if (!(page.name in READS_NOTHING))
      await note(page, () => inPage(view, failedReads, page.region, REASON));
    refusedOn.set(page.name, new Set(refused));
    for (const width of WIDTHS) {
      const at = ` at ${width}px`;
      if (width !== WIDTHS[0]) {
        await view.resize(width, 900);
        await holdStill(page, at);
      }
      await note(page, () => inPage(view, brokenLayout, page.region), at);
    }
    const reported = await view.evaluate<{ code: string; stack: string }[]>(
      "globalThis.__SOLID_DIAGNOSTIC_STACKS__",
    );
    if (reported.length)
      found.set(
        `${page.name}: Solid diagnostic`,
        reported.map(({ code, stack }) => `${code}\n${stack}`),
      );
  }

  const shell = refusedOn.get(BACKDROP);
  expect({
    broken: Object.fromEntries([...found].filter(([key]) => !known.has(key))),
    noLongerBroken: [...known].filter((key) => !found.has(key)),
    readsAfterAll: Object.keys(READS_NOTHING).filter((name) => {
      const reads = refusedOn.get(name);
      return !reads || [...reads].some((path) => !shell?.has(path));
    }),
    goesElsewhere: [...elsewhere].sort(),
  }).toEqual({
    broken: {},
    noLongerBroken: [],
    readsAfterAll: [],
    goesElsewhere: Object.keys(GOES_ELSEWHERE).sort(),
  });
}, 180_000);

test("the shell sets the theme before the app runs", async () => {
  await view.navigate(`${ORIGIN}/`);
  expect(await view.evaluate<string>("document.title")).toContain("Hephaestus");
  expect(
    await view.evaluate<string>("document.documentElement.dataset.theme"),
  ).toMatch(/^(phosphor|paper)$/);
}, 30_000);
