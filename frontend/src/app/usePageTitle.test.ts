import { expect, test } from "bun:test";
import { titleFor } from "./usePageTitle";

test("a thread's page is titled by the thread, and by the page until it has a name", () => {
  expect(titleFor("/chat/c1", "Fix the roof")).toBe("Fix the roof");
  expect(titleFor("/chat/c1", null)).toBe("Chat");
});

test("no other page takes the open thread's title", () => {
  expect(titleFor("/calendar", "Fix the roof")).toBe("Calendar");
  expect(titleFor("/", "Fix the roof")).toBe("Overview");
});

test("a path nothing answers is a page that isn't there", () => {
  expect(titleFor("/nowhere", null)).toBe("Page not found");
});
