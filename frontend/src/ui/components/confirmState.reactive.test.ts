import { afterEach, expect, test } from "bun:test";
import { flush } from "solid-js";
import { discardThen } from "../discard";
import {
  confirm,
  current,
  enterConfirms,
  gated,
  settle,
  setTyped,
  type ConfirmChoice,
} from "./confirmState";

const answer = (choice: ConfirmChoice): void => {
  settle(choice);
  flush();
};

afterEach(() => answer("cancel"));

test("the keyboard confirms a plain question but not a destructive one", () => {
  void confirm({ title: "Restart?", confirmLabel: "Restart" });
  flush();
  expect(enterConfirms()).toBe(true);

  void confirm({ title: "Delete?", confirmLabel: "Delete", tone: "alert" });
  flush();
  expect(enterConfirms()).toBe(false);
});

test("a destructive question confirms by keyboard once its word is typed", () => {
  const ask = () =>
    void confirm({
      title: "Clear everything?",
      confirmLabel: "Clear",
      tone: "alert",
      requireText: "clear",
    });
  ask();
  flush();
  expect(gated()).toBe(true);
  expect(enterConfirms()).toBe(false);
  setTyped("clear");
  flush();
  expect(enterConfirms()).toBe(true);

  // A question that replaces this one starts with nothing typed.
  ask();
  flush();
  expect(enterConfirms()).toBe(false);
});

test("nothing unsaved leaves at once; unsaved edits leave only on Discard", async () => {
  const log: string[] = [];
  void discardThen(false, () => log.push("clean"));
  expect(log).toEqual(["clean"]);
  flush();
  expect(current()).toBeNull();

  const kept = discardThen(true, () => log.push("kept"));
  flush();
  expect(current()?.title).toBe("Discard your changes?");
  answer("cancel");
  await kept;
  expect(log).toEqual(["clean"]);

  const discarded = discardThen(true, () => log.push("discarded"));
  flush();
  answer("confirm");
  await discarded;
  expect(log).toEqual(["clean", "discarded"]);
});
