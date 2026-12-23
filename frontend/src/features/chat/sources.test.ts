import { expect, test } from "bun:test";
import { passageName } from "./sources";

test("a passage is named by its title, never by a raw id", () => {
  const id = "712c2fc51c7c401eb3eda3ee0c0476ad";
  expect(passageName("Today at a glance", "surf-conversations")).toBe(
    "Today at a glance",
  );
  expect(passageName("notes/a.md", id)).toBe("notes/a.md");
  expect(passageName(id, "surf-conversations")).toBe("Thread");
  expect(passageName(undefined, "surf-routines")).toBe("Routines");
  expect(passageName(`${id}#2`, id)).toBe("Your files");
});
