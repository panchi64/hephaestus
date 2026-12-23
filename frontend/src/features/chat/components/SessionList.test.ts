import { afterAll, expect, spyOn, test } from "bun:test";
import { createComponent, renderToString } from "@solidjs/web";
import { api } from "~/lib/api";
import type { ContextMenuApi } from "~/ui";
import { threadTree, threadTreeDirectories } from "../__fixtures__/threadTree";
import { SessionList } from "./SessionList";

const get = spyOn(api, "get").mockResolvedValue([]);
afterAll(() => get.mockRestore());

const menu = {
  triggerProps: () => ({}),
  isOpen: () => false,
  openAt: () => {},
} as unknown as ContextMenuApi;

/** Each section and the rows drawn in it, indented by how deeply they nest. A thread's
 *  agent threads are drawn only while its fold is open. */
function outline(currentId: string | null): string[] {
  const html = renderToString(() =>
    createComponent(SessionList, {
      sessions: () => threadTree,
      currentId,
      menu,
      onSelect: () => {},
      directories: threadTreeDirectories,
      onNewThread: () => {},
      query: () => "",
      onClearQuery: () => {},
      privateArea: {
        unlocked: true,
        loading: false,
        onUnlock: () => {},
        onLock: () => {},
        onNewThread: () => {},
      },
    }),
  );
  const lines: string[] = [];
  let depth = 0;
  new HTMLRewriter()
    .on("[data-section]", {
      element: (el) => void lines.push(`# ${el.getAttribute("data-section")}`),
    })
    .on("[data-thread-log] .heph-collapse", {
      element: (el) => {
        depth++;
        el.onEndTag(() => void depth--);
      },
    })
    .on("[data-row-id]", {
      element: (el) => void lines.push(el.getAttribute("data-row-id")!),
    })
    .on("[data-thread-log] button[title]", {
      element: (el) =>
        void lines.push(`${"  ".repeat(depth)}${el.getAttribute("title")}`),
    })
    .transform(html);
  return lines;
}

test("agent threads nest under their parent, down to the one being read", () => {
  expect(outline("great")).toEqual([
    "# recency:March 2024",
    "loose-b",
    "loose-a",
    "  sub-late",
    "    grand",
    "      great",
    "  sub-early",
    "orphan",
    "# directory:p",
    "filed",
    "# private",
    "secret-stray",
    "secret",
  ]);
});

test("a project's and the Private area's threads nest within their own section", () => {
  expect(outline("filed-sub")).toEqual([
    "# recency:March 2024",
    "loose-b",
    "loose-a",
    "orphan",
    "# directory:p",
    "filed",
    "  filed-sub",
    "# private",
    "secret-stray",
    "secret",
  ]);
  expect(outline("secret-sub").slice(-4)).toEqual([
    "# private",
    "secret-stray",
    "secret",
    "  secret-sub",
  ]);
});
