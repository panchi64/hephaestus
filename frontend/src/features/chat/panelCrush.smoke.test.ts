/**
 * The side panel's lists in the real app, with more in them than fits: rows keep their height
 * and scroll, whatever height the pane is given.
 */
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { useDevServer, waitFor } from "../../../test/devServer";
import { inPage } from "../../../test/pageProbe";
import {
  EMPTY_WORKSPACE,
  json,
  OPENING,
  useStandInBackend,
} from "../../../test/standInBackend";

const NOW = new Date().toISOString();

const commands = Array.from({ length: 30 }, (_, i) => ({
  id: `cmd${i}`,
  name: "shell_run_command",
  args: { command: `uv run pytest tests/test_module_${i}.py -q --no-header` },
  status: i % 5 === 0 ? "error" : "ok",
  result: {
    ok: i % 5 !== 0,
    exit_code: i % 5 === 0 ? 1 : 0,
    stdout: "4 passed in 3.21s\n",
    stderr: i % 5 === 0 ? "Traceback (most recent call last):\n".repeat(6) : "",
    duration_ms: 3970,
    reach: "offline",
    fenced: true,
  },
}));

const branchFiles = Array.from({ length: 14 }, (_, i) => ({
  path: `frontend/src/features/chat/components/Surface${i}.tsx`,
  oldPath: null,
  status: "modified",
  insertions: 2,
  deletions: 1,
  binary: false,
  category: "code",
  risk: i === 0 ? "high" : "normal",
  reason: i === 0 ? "Changes what gets installed." : "Source change.",
}));

const patch = branchFiles
  .map(({ path }) =>
    [
      `diff --git a/${path} b/${path}`,
      `--- a/${path}`,
      `+++ b/${path}`,
      "@@ -1,3 +1,4 @@ export function Surface() {",
      " const open = true;",
      "-return null;",
      "+const shown = open;",
      "+return shown;",
      " }",
    ].join("\n"),
  )
  .join("\n");

const row = {
  id: "t",
  title: "A long thread",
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
    return json({ subagents: [], latest_run_id: null });
  if (pathname === "/conversations/t/changes")
    return json({
      worktree: true,
      projects: [
        {
          projectId: "p",
          name: "operator-notes",
          homePath: "~/projects/operator-notes",
          files: Array.from({ length: 12 }, (_, i) => ({
            id: `c${i}`,
            path: `meetings/2026/notes-${i}.md`,
            status: "modified",
            reverted: false,
            revertible: true,
          })),
        },
      ],
    });
  if (pathname === "/worktrees/t")
    return json({
      conversationId: "t",
      projectId: "p",
      branch: "agent/t",
      baseRef: "dev",
      filesChanged: branchFiles.length,
      insertions: 28,
      deletions: 14,
      patch,
      active: true,
      files: branchFiles,
      ahead: 2,
      behind: 0,
      lastCommitAt: NOW,
    });
  if (pathname === "/conversations/t")
    return json({
      ...row,
      messages: [
        {
          id: "u",
          role: "user",
          content: "Run them all",
          tools: [],
          created_at: NOW,
        },
        {
          id: "a",
          role: "assistant",
          content: "Done.",
          tools: commands,
          segments: [
            ...commands.map(({ id }) => ({ kind: "tool", tool_call_id: id })),
            { kind: "text", text: "Done." },
          ],
          created_at: NOW,
        },
      ],
      context: null,
      permission_level: "auto",
      active_run: null,
    });
  return undefined;
});
const ORIGIN = useDevServer();

let view: Bun.WebView;
beforeAll(async () => {
  view = new Bun.WebView({ headless: true, width: 1600, height: 900 });
  await view.navigate(`${ORIGIN}/chat/t`);
  await waitFor(
    "the thread",
    async () =>
      Boolean(
        await view.evaluate(
          `document.querySelector("main")?.innerText.includes("Done.")`,
        ),
      ),
    30_000,
    50,
  );
}, 60_000);
afterAll(() => view.close());

/** Text cut by an ancestor that doesn't scroll, and text drawn over other text. Runs in the
 *  page. */
function crushed(region: string): string[] {
  const root = document.querySelector<HTMLElement>(region);
  if (!root) return [`${region} is not on screen`];
  const found: string[] = [];
  const boxes: { text: string; top: number; bottom: number; el: Element }[] =
    [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const el = node.parentElement;
    const text = node.textContent?.trim() ?? "";
    if (!el || !text || !el.checkVisibility() || el.closest(".sr-only"))
      continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const box = range.getBoundingClientRect();
    if (box.height === 0) continue;
    for (let up = el; up !== root && up.parentElement; up = up.parentElement) {
      const { overflowY } = getComputedStyle(up);
      if (overflowY === "auto" || overflowY === "scroll") break;
      if (overflowY === "visible" || up.closest("[inert]")) continue;
      const clip = up.getBoundingClientRect();
      if (box.bottom > clip.bottom + 3 || box.top < clip.top - 3) {
        found.push(`cut: ${text.slice(0, 40)}`);
        break;
      }
    }
    // A pinned heading is meant to lie over what scrolls beneath it.
    if (!el.closest(".sticky"))
      boxes.push({ text, top: box.top, bottom: box.bottom, el });
  }
  const paths = boxes.filter(({ text }) => /\.(md|tsx)$|^uv run/.test(text));
  paths.sort((a, b) => a.top - b.top);
  for (let i = 1; i < paths.length; i++)
    if (paths[i].top < paths[i - 1].bottom - 4)
      found.push(`over: ${paths[i - 1].text} and ${paths[i].text}`);
  return found;
}

async function show(
  tab: string,
  below: string | null,
  height: number,
): Promise<void> {
  await view.evaluate(
    `localStorage.setItem("heph.chat.viewer.v5", ${JSON.stringify(
      JSON.stringify({
        t: {
          panel: {
            open: true,
            tab,
            below: below && { surface: below, ratio: 0.5 },
          },
          focused: tab,
        },
      }),
    )})`,
  );
  await view.resize(1600, height);
  await view.navigate(`${ORIGIN}/chat/t`);
  for (const id of below ? [tab, below] : [tab])
    await waitFor(
      `the ${id} view`,
      async () =>
        Boolean(
          await view.evaluate(
            `/pytest|Surface0/.test(document.querySelector("#viewport-${id}")?.textContent ?? "")`,
          ),
        ),
      15_000,
      30,
    );
  await Bun.sleep(400);
}

describe("a list longer than its pane", () => {
  test.each([
    ["commands", null, 900],
    ["commands", null, 300],
    ["diff", null, 900],
    ["diff", null, 300],
    ["diff", "commands", 900],
    ["commands", "diff", 900],
  ] as const)(
    "%s over %s at %ipx tall keeps every row whole",
    async (tab, below, height) => {
      await show(tab, below, height);
      for (const id of below ? [tab, below] : [tab])
        expect(await inPage(view, crushed, `#viewport-${id}`)).toEqual([]);
    },
    30_000,
  );
});
