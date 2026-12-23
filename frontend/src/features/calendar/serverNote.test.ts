import { expect, test } from "bun:test";
import type { Calendar } from "./model";
import { saveNote } from "./serverNote";

const local: Calendar = {
  id: "l",
  name: "Personal",
  tone: "nominal",
  synced: false,
  readOnly: false,
};
const linked: Calendar = { ...local, id: "w", name: "Work", synced: true };

test("only an event on a linked calendar gets a note", () => {
  expect(saveNote(undefined, linked)).toBeNull();
  expect(saveNote(local, linked)).toBeNull();
  expect(saveNote(linked, linked)).toBe(
    "Saving changes the copy on the calendar's server too. If other people are invited, the server may tell them.",
  );
});

test("leaving the server says what doesn't come along", () => {
  expect(saveNote(linked, local)).toContain("deletes the event");
});
