import { expect, test } from "bun:test";
import { destinationOf } from "./destination";

test("a notice about a thread opens it, whatever its kind", () => {
  expect(destinationOf({ kind: "reminder", conversationId: "c1" })).toEqual({
    at: "thread",
    id: "c1",
  });
});

test("a notice with no thread opens what it is about", () => {
  expect(destinationOf({ kind: "vm_down", conversationId: null })).toEqual({
    at: "settings",
    section: "platform-vm",
  });
  expect(destinationOf({ kind: "reminder", conversationId: null })).toEqual({
    at: "page",
    path: "/tasks",
  });
});
