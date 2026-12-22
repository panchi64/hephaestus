import { expect, test } from "bun:test";
import { flush } from "solid-js";
import {
  accentOverrides,
  resetAllAccents,
  restoreAccents,
  update,
} from "./accent-overrides";

test("undoing a reset keeps a color picked since", () => {
  update({
    phosphor: { accent: "#112233", "accent-warn": "#445566" },
    paper: { accent: "#778899" },
  });
  flush();
  const cleared = resetAllAccents();
  flush();
  expect(accentOverrides()).toEqual({});

  update({ phosphor: { accent: "#aabbcc" } });
  flush();
  restoreAccents(cleared);
  flush();
  expect(accentOverrides()).toEqual({
    phosphor: { accent: "#aabbcc", "accent-warn": "#445566" },
    paper: { accent: "#778899" },
  });
  update({});
});
