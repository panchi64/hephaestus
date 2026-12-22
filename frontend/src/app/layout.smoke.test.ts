/**
 * Layouts that need answered reads or a state of their own, which the page walk
 * (`boot.smoke.test.ts`) can't give them. The real app over a stand-in backend.
 */
import { afterEach, beforeEach, expect, test } from "bun:test";
import { useDevServer, waitFor } from "../../test/devServer";
import {
  EMPTY_WORKSPACE,
  OPENING,
  silentStream,
  useStandInBackend,
} from "../../test/standInBackend";

const NOW = "2026-12-22T10:00:00Z";
const THREAD = {
  id: "full",
  title: "Everything at once",
  private: false,
  created_at: NOW,
  updated_at: NOW,
  message_count: 1,
  preview: null,
  model: null,
};

const MODEL = "a-model-with-quite-a-long-name-32b-instruct";
const ENDPOINT = {
  id: "e1",
  name: "Local",
  provider: "openai-compatible",
  base_url: "http://127.0.0.1:9/v1",
  model: MODEL,
  has_api_key: false,
  context_window: 100_000,
  native_tools: true,
  vision: false,
  thinking: false,
  effort: null,
  max_concurrent_runs: null,
  enabled: true,
  last_status: "ok",
  last_error_category: "ok",
  last_error_detail: null,
  last_checked_at: NOW,
};

useStandInBackend(
  {
    ...OPENING,
    ...EMPTY_WORKSPACE,
    "/host/file-picker": { available: true },
    "/models/endpoints": [ENDPOINT],
    "/models/roles": {
      main: {
        endpoint_ids: [ENDPOINT.id],
        model: MODEL,
        context_window: 100_000,
        implicit: false,
        background_shares_endpoint: false,
      },
    },
    "/conversations": [THREAD],
    "/chat": { conversation_id: THREAD.id, run_id: "run" },
    [`/conversations/${THREAD.id}`]: {
      ...THREAD,
      messages: [],
      context: {
        used: 100_000,
        window: 100_000,
        fraction: 1,
        level: "alert",
        parts: null,
      },
      permission_level: "full",
    },
  },
  (pathname) => (pathname === "/runs/run/events" ? silentStream() : undefined),
);
const ORIGIN = useDevServer();

let view: Bun.WebView;
const js = <T>(source: string): Promise<T> => view.evaluate<T>(source);
const until = (what: string, source: string): Promise<void> =>
  waitFor(what, async () => Boolean(await js(source)), 20_000);

beforeEach(() => {
  view = new Bun.WebView({ headless: true, width: 420, height: 860 });
});
afterEach(() => view.close());

const LEVEL = `document.querySelector('main [aria-label="Permission level"]')`;

/** Which of the strip's controls are cut: one whose text is shortened, or that a clipping
 *  box or the control beside it covers. */
const cutControls = (): Promise<string[]> =>
  js(`(() => {
    const bar = ${LEVEL}.closest(".heph-status-recede");
    const shown = [...bar.querySelectorAll("button")].filter((el) => el.checkVisibility());
    const box = (el) => el.getBoundingClientRect();
    return shown.filter((el, i) => {
      if (el.getAttribute("aria-label") === "Active model") return false;
      const text = [...el.querySelectorAll(".truncate")].some((t) => t.scrollWidth > t.clientWidth);
      const next = shown[i + 1];
      return text || el.scrollWidth > el.clientWidth || box(el).right > box(bar).right + 1 ||
        (next && box(next).left < box(el).right - 1);
    }).map((el) => el.getAttribute("aria-label") ?? el.innerText);
  })()`);

test("a phone's composer keeps the permission level whole, and shortens the model for it", async () => {
  await view.navigate(`${ORIGIN}/chat/${THREAD.id}`);
  await until("the level", `${LEVEL}?.innerText.trim() === "full"`);
  expect(await cutControls()).toEqual([]);

  await js(`(() => {
    const field = document.querySelector("main textarea");
    field.focus();
    field.value = "Go on";
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);
  await Bun.sleep(100);
  await js(
    `document.querySelector("main textarea").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", metaKey: true, bubbles: true, cancelable: true }))`,
  );
  await until("the run", `!!document.querySelector('[data-tone="stop"]')`);
  await js(`(() => {
    const field = document.querySelector("main textarea");
    field.value = "No, the other one";
    field.dispatchEvent(new InputEvent("input", { bubbles: true }));
  })()`);
  await until(
    "the correction",
    `document.querySelector('[data-tone="stop"]').innerText.trim().toLowerCase() === "correct"`,
  );
  expect(await cutControls()).toEqual([]);
  expect(await js<string>(`${LEVEL}.innerText.trim()`)).toBe("full");
}, 120_000);

test("a setting's text leaves its control room and whole", async () => {
  await view.navigate(`${ORIGIN}/calendar?settings=data`);
  const buttons = `[...document.querySelectorAll('[role="dialog"] button')].filter((b) => b.textContent.trim() === "Delete all")`;
  await until("the rows", `${buttons}.length > 0`);
  const rows = await js<{ gap: number; cut: boolean }[]>(
    `${buttons}.map((b) => ({
      gap: b.getBoundingClientRect().left - b.parentElement.previousElementSibling.getBoundingClientRect().right,
      cut: b.scrollWidth > b.clientWidth || b.offsetHeight > 32,
    }))`,
  );
  for (const { gap, cut } of rows) {
    expect(gap).toBeGreaterThanOrEqual(16);
    expect(cut).toBe(false);
  }
}, 120_000);

test("Browse lines up with its field, hint or no hint", async () => {
  await view.navigate(`${ORIGIN}/calendar?settings=projects`);
  const browse = `[...document.querySelectorAll('[role="dialog"] button')].find((b) => b.textContent.trim() === "Browse")`;
  await until("Browse", `!!${browse}`);
  const [field, button] = await js<[number, number]>(`(() => {
    const box = (el) => el.getBoundingClientRect();
    const button = ${browse};
    return [box(button.parentElement.querySelector("input")).bottom, box(button).bottom];
  })()`);
  expect(button).toBe(field);
}, 120_000);
