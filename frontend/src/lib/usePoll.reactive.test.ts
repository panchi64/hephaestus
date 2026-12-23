import { afterEach, beforeEach, expect, jest, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { usePoll, type PollOptions } from "./usePoll";

class FakeDocument extends EventTarget {
  visibilityState: "visible" | "hidden" = "visible";
  show(state: "visible" | "hidden"): void {
    this.visibilityState = state;
    this.dispatchEvent(new Event("visibilitychange"));
  }
}

const saved = {
  document: Object.getOwnPropertyDescriptor(globalThis, "document"),
  window: Object.getOwnPropertyDescriptor(globalThis, "window"),
};
const stub = (name: "document" | "window", value: EventTarget): void => {
  Object.defineProperty(globalThis, name, { value, configurable: true });
};

let page: FakeDocument;

beforeEach(() => {
  jest.useFakeTimers();
  page = new FakeDocument();
  stub("document", page);
  stub("window", new EventTarget());
});

afterEach(() => {
  jest.useRealTimers();
  for (const name of ["document", "window"] as const) {
    const was = saved[name];
    if (was) Object.defineProperty(globalThis, name, was);
    else Reflect.deleteProperty(globalThis, name);
  }
});

function start(options: PollOptions) {
  let ticks = 0;
  const dispose = createRoot((done) => {
    usePoll(() => ticks++, 100, options);
    return done;
  });
  flush();
  return { ticks: () => ticks, dispose };
}

test("a visible-only poll holds no timer while the tab is hidden", () => {
  const poll = start({ visibleOnly: true });
  jest.advanceTimersByTime(250);
  expect(poll.ticks()).toBe(2);

  page.show("hidden");
  expect(jest.getTimerCount()).toBe(0);
  jest.advanceTimersByTime(1000);
  expect(poll.ticks()).toBe(2);

  page.show("visible");
  expect(poll.ticks()).toBe(3);
  jest.advanceTimersByTime(100);
  expect(poll.ticks()).toBe(4);
  poll.dispose();
});

test("a poll started in a hidden tab waits for it to show", () => {
  page.visibilityState = "hidden";
  const poll = start({ visibleOnly: true });
  expect(jest.getTimerCount()).toBe(0);
  page.show("visible");
  jest.advanceTimersByTime(100);
  expect(poll.ticks()).toBe(2);
  poll.dispose();
});

test("disposal clears the timer and stops following the tab", () => {
  const poll = start({ visibleOnly: true });
  poll.dispose();
  page.show("hidden");
  page.show("visible");
  jest.advanceTimersByTime(1000);
  expect(jest.getTimerCount()).toBe(0);
  expect(poll.ticks()).toBe(0);
});

test("a visible-only poll that is off stays off when the tab shows", () => {
  const [on, setOn] = createSignal(false);
  const poll = start({ visibleOnly: true, while: on });
  page.show("hidden");
  page.show("visible");
  expect(jest.getTimerCount()).toBe(0);
  setOn(true);
  flush();
  jest.advanceTimersByTime(100);
  expect(poll.ticks()).toBe(1);
  poll.dispose();
});

test("a plain poll keeps ticking while the tab is hidden", () => {
  const poll = start({});
  page.show("hidden");
  jest.advanceTimersByTime(300);
  expect(poll.ticks()).toBe(3);
  poll.dispose();
});
