import { expect, test } from "bun:test";
import { createComponent, renderToString } from "@solidjs/web";
import { QueueChoiceDock } from "./QueueChoiceDock";

const shown = (canPause: boolean): string =>
  renderToString(() =>
    createComponent(QueueChoiceDock, {
      queue: { endpoint: "LM Studio", position: 1, canPause },
      onPause: async () => true,
    }),
  );

test("a message behind unattended work is offered the pause", () => {
  const html = shown(true);
  expect(html).toContain("Waiting for LM Studio");
  expect(html).toContain("Pause it");
  expect(html).toContain("Keep waiting");
});

test("behind the operator's own turns there is nothing to choose", () => {
  expect(shown(false)).not.toContain("Pause it");
});
