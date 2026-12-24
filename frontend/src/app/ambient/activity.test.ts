import { describe, expect, test } from "bun:test";
import type { ChatSummary } from "~/features/chat/model";
import {
  activityLoad,
  diffActivity,
  liveSubagents,
  stationActivity,
} from "./activity";

const row = (id: string, over: Partial<ChatSummary> = {}): ChatSummary => ({
  id,
  title: id,
  updatedAt: "2026-10-20T00:00:00Z",
  createdAt: "2026-10-20T00:00:00Z",
  messageCount: 1,
  ...over,
});

describe("activityLoad", () => {
  test("counts live threads, and a wait on the operator twice", () => {
    expect(
      activityLoad([
        row("a", { activity: "running" }),
        row("b", { activity: "queued" }),
        row("c", { activity: "awaiting_input" }),
        row("d"),
      ]),
    ).toBe(4);
  });

  test("leaves spawned threads to the aurora", () => {
    expect(
      activityLoad([
        row("a", { activity: "running" }),
        row("child", { activity: "running", parentId: "a" }),
      ]),
    ).toBe(1);
  });
});

describe("stationActivity", () => {
  const closed = { id: null, busy: false, awaiting: false };

  test("counts what the rail marks, and lists the longest wait first", () => {
    expect(
      stationActivity(
        [
          row("a", { activity: "running" }),
          row("b", { activity: "queued" }),
          row("c", { agentsWorking: 1 }),
          row("new", {
            activity: "awaiting_input",
            updatedAt: "2026-10-20T02:00:00Z",
          }),
          row("old", {
            activity: "awaiting_input",
            updatedAt: "2026-10-20T01:00:00Z",
          }),
          row("child", { activity: "running", parentId: "a" }),
          row("rest"),
        ],
        closed,
      ),
    ).toEqual({ running: 3, waiting: ["old", "new"] });
  });

  test("counts the open thread before the list catches up, and once after", () => {
    const busy = { id: "a", busy: true, awaiting: false };
    expect(stationActivity([row("a")], busy).running).toBe(1);
    expect(
      stationActivity([row("a", { activity: "running" })], busy).running,
    ).toBe(1);
    expect(
      stationActivity([row("a")], { id: "a", busy: true, awaiting: true }),
    ).toEqual({ running: 0, waiting: ["a"] });
  });

  test("leaves an open spawned thread out", () => {
    expect(
      stationActivity([row("a", { parentId: "p" })], {
        id: "a",
        busy: true,
        awaiting: false,
      }),
    ).toEqual({ running: 0, waiting: [] });
  });
});

describe("liveSubagents", () => {
  test("counts only spawned threads with a live run", () => {
    expect(
      liveSubagents([
        row("a", { activity: "running" }),
        row("b", { activity: "running", parentId: "a" }),
        row("c", { activity: "awaiting_input", parentId: "a" }),
        row("d", { parentId: "a" }),
      ]),
    ).toBe(2);
  });
});

describe("diffActivity", () => {
  test("the first read fires nothing", () => {
    const { strikes } = diffActivity(undefined, [
      row("a", { activity: "running" }),
    ]);
    expect(strikes).toEqual([]);
  });

  test("each transition strikes in its tone", () => {
    const { snapshot } = diffActivity(undefined, [
      row("start"),
      row("ask", { activity: "running" }),
      row("ok", { activity: "running" }),
      row("fail", { activity: "running" }),
    ]);
    const { strikes } = diffActivity(snapshot, [
      row("start", { activity: "running" }),
      row("ask", { activity: "awaiting_input" }),
      row("ok", { lastOutcome: "done" }),
      row("fail", { lastOutcome: "error" }),
      row("new", { activity: "queued" }),
    ]);
    expect(strikes).toEqual([
      { threadId: "start", tone: "info" },
      { threadId: "ask", tone: "warn" },
      { threadId: "ok", tone: "nominal" },
      { threadId: "fail", tone: "alert" },
      { threadId: "new", tone: "info" },
    ]);
  });

  test("a thread parked on a question strikes in the question's tone", () => {
    const { snapshot } = diffActivity(undefined, [
      row("ask", { activity: "running" }),
    ]);
    const { strikes } = diffActivity(snapshot, [
      row("ask", { activity: "awaiting_input", awaitingKind: "question" }),
    ]);
    expect(strikes).toEqual([{ threadId: "ask", tone: "info" }]);
  });

  test("an unchanged row fires nothing, and neither does a resumed one", () => {
    const { snapshot } = diffActivity(undefined, [
      row("a", { activity: "running" }),
      row("b", { activity: "awaiting_input" }),
    ]);
    const { strikes } = diffActivity(snapshot, [
      row("a", { activity: "running" }),
      row("b", { activity: "running" }),
    ]);
    expect(strikes).toEqual([]);
  });

  test("spawned threads never strike", () => {
    const { snapshot } = diffActivity(undefined, [
      row("child", { parentId: "a" }),
    ]);
    const { strikes } = diffActivity(snapshot, [
      row("child", { parentId: "a", activity: "running" }),
    ]);
    expect(strikes).toEqual([]);
  });
});
