import { expect, test } from "bun:test";
import { placementFor } from "./workPlacement";

test.each([
  [0, "strip"],
  [63, "strip"],
  [64, "ribbon"],
  [269, "ribbon"],
  [270, "lane"],
  [400, "lane"],
])("%ipx beside the text draws the %s", (room, placement) => {
  expect<string>(placementFor(room)).toBe(placement);
});
