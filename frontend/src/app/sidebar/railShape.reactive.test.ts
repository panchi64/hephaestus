import { afterEach, expect, test } from "bun:test";
import { flush } from "solid-js";
import {
  COLLAPSED_WIDTH,
  closeRailOverPage,
  railCollapsed,
  railOverPage,
  railWidth,
  setRailCollapsed,
  setRailNarrow,
  toggleRailCollapsed,
} from "./railShape";

afterEach(() => {
  setRailNarrow(false);
  flush();
  setRailCollapsed(false);
  flush();
});

const narrow = (on: boolean) => {
  setRailNarrow(on);
  flush();
};
const toggle = () => {
  toggleRailCollapsed();
  flush();
};

for (const collapsed of [false, true]) {
  test(`a wide window's ${collapsed ? "collapsed" : "open"} rail survives a narrow one`, () => {
    setRailCollapsed(collapsed);
    flush();
    narrow(true);
    expect(railCollapsed()).toBe(true);
    toggle();
    expect(railOverPage()).toBe(true);
    narrow(false);
    expect(railCollapsed()).toBe(collapsed);
  });
}

test("a narrow window opens the rail over the page and puts it away", () => {
  narrow(true);
  expect(railWidth()).toBe(COLLAPSED_WIDTH);
  toggle();
  expect(railWidth()).toBeGreaterThan(COLLAPSED_WIDTH);
  closeRailOverPage();
  flush();
  expect(railCollapsed()).toBe(true);
});

test("a wide window's rail never lies over the page, and choosing leaves it open", () => {
  closeRailOverPage();
  flush();
  expect(railOverPage()).toBe(false);
  expect(railCollapsed()).toBe(false);
});
