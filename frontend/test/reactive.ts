import { afterEach, beforeEach } from "bun:test";
import { OBSERVE } from "solid-js";

/* Preload for `*.reactive.test.ts`, which run against Solid's development build
   (`bun run test:reactive`). Every diagnostic the runtime reports during a test fails
   it — an untracked read, a write in an owned scope, a leaked owner — so a reactivity
   mistake fails the suite instead of surfacing as a stale screen. The code's repair is
   in node_modules/solid-js/skills/reactivity-diagnostics/SKILL.md. */

if (!OBSERVE)
  throw new Error(
    "test:reactive must resolve Solid's development build (--conditions browser --conditions development)",
  );
const diagnostics = OBSERVE.diagnostics;

let capture: ReturnType<typeof diagnostics.capture> | undefined;

beforeEach(() => {
  capture = diagnostics.capture();
});

afterEach(() => {
  const events = capture?.stop() ?? [];
  capture = undefined;
  if (events.length === 0) return;
  const lines = events.map((e) => {
    const where = [e.ownerPath?.join(" › "), e.loc].filter(Boolean).join(" at ");
    return `[${e.code}] ${e.message}${where ? `\n    in ${where}` : ""}`;
  });
  throw new Error(`Solid reported ${events.length} diagnostic(s):\n${lines.join("\n")}`);
});
