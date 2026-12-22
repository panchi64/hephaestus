import { afterAll, beforeAll } from "bun:test";
import { join } from "node:path";

const FRONTEND_ROOT = join(import.meta.dir, "..");

/** Polls until `check` passes, so a test waits on the condition rather than on a
 *  fixed sleep that is either flaky or slow. */
export async function waitFor(
  what: string,
  check: () => Promise<boolean>,
  timeoutMs: number,
  everyMs = 250,
): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let lastError: unknown;
  while (Date.now() < deadline) {
    try {
      if (await check()) return;
    } catch (error) {
      lastError = error;
    }
    await Bun.sleep(everyMs);
  }
  throw new Error(
    `timed out after ${timeoutMs}ms waiting for ${what}` +
      (lastError ? ` (last error: ${lastError})` : ""),
  );
}

function freePort(): number {
  const probe = Bun.serve({ port: 0, fetch: () => new Response() });
  const port = probe.port;
  void probe.stop(true);
  if (port === undefined) throw new Error("no free port for the dev server");
  return port;
}

/** Runs the real dev server for the calling file's tests on a free port, and returns
 *  its origin. Bun's default hook timeout is shorter than a cold first bundle. */
export function useDevServer(): string {
  const port = freePort();
  let dev: ReturnType<typeof Bun.spawn> | undefined;
  const origin = `http://127.0.0.1:${port}`;
  beforeAll(async () => {
    dev = Bun.spawn(["bun", "run", "dev", "--port", String(port)], {
      cwd: FRONTEND_ROOT,
      stdout: "ignore",
      stderr: "ignore",
      env: { ...process.env, BROWSER: "none" },
    });
    await waitFor(
      "the dev server to serve",
      async () => (await fetch(origin)).ok,
      90_000,
    );
  }, 100_000);
  afterAll(() => {
    dev?.kill();
  });
  return origin;
}
