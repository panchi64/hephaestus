/**
 * Adding a folder from the composer in the real app: from the home page into a new thread, in
 * a thread already there, and the strip at the widths where its cells change.
 */
import { afterAll, afterEach, beforeAll, expect, test } from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";
import {
  EMPTY_WORKSPACE,
  json,
  OPENING,
  useStandInBackend,
} from "../../../test/standInBackend";

const NOW = new Date().toISOString();
const row = {
  id: "t",
  title: "Lost orders",
  private: false,
  created_at: NOW,
  updated_at: NOW,
  message_count: 0,
  preview: null,
  model: null,
};

let chosen: string | null = "/home/ada/Pictures";
let folders: object[] = [];
let sent: Record<string, unknown> | undefined;

useStandInBackend(
  { ...OPENING, ...EMPTY_WORKSPACE },
  async (pathname, request) => {
    if (pathname === "/host/file-picker")
      // A failed probe must not keep the folder window from opening.
      return request.method === "GET"
        ? json({ detail: "unavailable" }, 503)
        : json({ path: chosen });
    if (pathname === "/operator/folders/check") {
      const { path } = (await request.json()) as { path: string };
      return json({ path, name: path.split("/").at(-1) });
    }
    if (pathname === "/operator/conversations/t/folders") {
      if (request.method === "POST")
        folders = [
          { projectId: "p", path: chosen, name: "Pictures", writable: true },
        ];
      return json({ folders, changed: true });
    }
    if (pathname === "/chat") {
      sent = (await request.json()) as Record<string, unknown>;
      return json({ detail: "Kept here for the test" }, 422);
    }
    if (pathname === "/conversations") return json([row]);
    if (pathname === "/conversations/t/subagents")
      return json({ subagents: [], latest_run_id: null });
    if (pathname === "/conversations/t")
      return json({
        ...row,
        messages: [],
        context: null,
        permission_level: "auto",
        active_run: null,
      });
    return undefined;
  },
);
const ORIGIN = useDevServer();

let view: Bun.WebView;
const js = <T>(source: string): Promise<T> => view.evaluate<T>(source);
const until = (what: string, source: string): Promise<void> =>
  waitFor(what, async () => Boolean(await js(source)), 15_000, 30);
const BUTTON = `document.querySelector('.heph-composer button[aria-label="Add a folder"]')`;
const labelled = (text: string, scope = "document"): string =>
  `[...${scope}.querySelectorAll("button")].find((b) => b.textContent.trim() === ${JSON.stringify(text)})`;
const CHIP = `document.querySelector('.heph-composer [title="/home/ada/Pictures"]')`;

beforeAll(() => {
  view = new Bun.WebView({ headless: true, width: 1400, height: 900 });
});
afterEach(async () => {
  expect(await js("globalThis.__SOLID_DIAGNOSTIC_STACKS__")).toEqual([]);
});
afterAll(() => view.close());

test("a folder chosen on the home page rides into the thread it starts", async () => {
  await view.navigate(`${ORIGIN}/`);
  await until("the folder button", `!!${BUTTON}`);
  await js(`${BUTTON}.click()`);
  await until("the notice", `!!${labelled("Choose folder")}`);
  await js(
    `document.querySelector('[role="dialog"] input[type="checkbox"]').click()`,
  );
  await js(`${labelled("Choose folder")}.click()`);
  await until("the chip", `!!${CHIP}`);
  expect(await js<string>(`${CHIP}.textContent`)).toContain("can edit");

  // Turned off, the notice stays away.
  chosen = "/home/ada/Scans";
  await js(`${BUTTON}.click()`);
  await until(
    "the second chip",
    `!!document.querySelector('.heph-composer [title="/home/ada/Scans"]')`,
  );
  chosen = "/home/ada/Pictures";

  await js(`(() => {
    const field = document.querySelector(".heph-composer textarea");
    field.value = "Sort these by date";
    field.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
  await until("Send", `!${"document.querySelector('.heph-send')"}.disabled`);
  await js(`document.querySelector(".heph-send").click()`);
  await waitFor("the send", async () => sent !== undefined, 15_000, 30);
  expect(sent!.folders).toEqual([
    { path: "/home/ada/Pictures", writable: true },
    { path: "/home/ada/Scans", writable: true },
  ]);
  // The refused thread keeps what it was going to be given.
  await until("the chip in the new thread", `!!${CHIP}`);
}, 60_000);

test("a thread already there is given one, and its chip says what can be done", async () => {
  await view.navigate(`${ORIGIN}/chat/t`);
  await until("the folder button", `!!${BUTTON}`);
  await js(`localStorage.removeItem("heph.folder-notice-off")`);
  await view.navigate(`${ORIGIN}/chat/t`);
  await until("the folder button", `!!${BUTTON}`);
  await js(`${BUTTON}.click()`);
  await until("the notice", `!!${labelled("Choose folder")}`);
  await js(`${labelled("Choose folder")}.click()`);
  await until("the chip", `!!${CHIP}`);
  await js(`${CHIP}.closest("button").click()`);
  await until(
    "its menu",
    `[...document.querySelectorAll('[role="menuitem"]')].some((i) => i.textContent.includes("Make read only"))`,
  );
}, 60_000);

test.each([384, 512, 704, 864])(
  "the strip's cells don't overlap at %ipx",
  async (width) => {
    await view.navigate(`${ORIGIN}/chat/t`);
    await until("the folder button", `!!${BUTTON}`);
    // The composer's own width decides, so it is set and not the window's.
    await js(
      `(() => { document.querySelector(".heph-composer").style.width = "${width}px"; })()`,
    );
    await Bun.sleep(300);
    const overlaps = await js<string[]>(`(() => {
      const composer = document.querySelector(".heph-composer");
      const edge = composer.getBoundingClientRect();
      const cells = [...composer.querySelectorAll(".heph-status-cell, .heph-send")]
        .map((e) => ({ name: e.getAttribute("aria-label") ?? e.textContent.trim(), box: e.getBoundingClientRect() }))
        .filter((c) => c.box.width > 0)
        .sort((a, b) => a.box.left - b.box.left);
      const bad = cells.slice(1).filter((c, i) => c.box.left < cells[i].box.right - 1).map((c) => c.name);
      return cells.at(-1).box.right > edge.right + 1 ? [...bad, "past the edge"] : bad;
    })()`);
    expect(overlaps).toEqual([]);
    const inStrip = await js<boolean>(`${BUTTON}.checkVisibility()`);
    // The frame's own border is outside the width the strip goes by.
    expect(inStrip).toBe(width - 2 >= 512);
    if (inStrip) return;
    await js(
      `document.querySelector('.heph-composer button[aria-label="More controls"]').click()`,
    );
    await until(
      "the button in the menu",
      `[...document.querySelectorAll("button")].some((b) => b.textContent.trim() === "add a folder" && b.checkVisibility())`,
    );
  },
  60_000,
);
