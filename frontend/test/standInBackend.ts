import { afterAll } from "bun:test";

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-headers": "*",
  "access-control-allow-methods": "*",
};

export const json = (body: unknown, status = 200): Response =>
  Response.json(body, { status, headers: CORS });

/** An event stream that says what `start` puts on it. */
export const eventStream = (
  start: (controller: ReadableStreamDefaultController<string>) => void,
): Response =>
  new Response(new ReadableStream<string>({ start }), {
    headers: { ...CORS, "content-type": "text/event-stream" },
  });

/** One that never says anything, so a run stays in flight. */
export const silentStream = (): Response => eventStream(() => {});

/** The reads without which the app shows a splash, a sign-in or the walkthrough. */
export const OPENING: Record<string, unknown> = {
  "/auth/status": {
    initialized: true,
    unlocked: true,
    auth_enabled: false,
    db_missing: false,
    workspace: "open",
    workspace_failure: null,
  },
  "/onboarding": { completed: true },
};

/** The reads the shell and the composer make in a workspace with nothing in it. */
export const EMPTY_WORKSPACE: Record<string, unknown> = {
  "/private/status": {
    pin_set: false,
    unlocked: false,
    relock_at: null,
    relock_minutes: 15,
  },
  "/projects": { projects: [], activeId: null },
  "/models/roles": {},
  "/models/endpoints": [],
  "/models/providers": [],
  "/plugins": [],
  "/agents": [],
  "/notifications": { items: [], unread_count: 0, next_cursor: null },
};

type Answer = Response | undefined | Promise<Response | undefined>;

/** Runs a backend for the calling file's tests and points the app at it. `answer` comes
 *  first and `fixed` covers what it leaves; anything else is not found. Call it before
 *  `useDevServer`, which hands the address on when it starts. */
export function useStandInBackend(
  fixed: Record<string, unknown>,
  answer: (pathname: string, request: Request) => Answer,
): void {
  const backend = Bun.serve({
    port: 0,
    idleTimeout: 0,
    async fetch(request) {
      if (request.method === "OPTIONS") return json(null);
      const { pathname } = new URL(request.url);
      const answered = await answer(pathname, request);
      if (answered) return answered;
      return pathname in fixed
        ? json(fixed[pathname])
        : json({ detail: "not found" }, 404);
    },
  });
  process.env.PUBLIC_API_BASE = `http://127.0.0.1:${backend.port}`;
  afterAll(() => {
    delete process.env.PUBLIC_API_BASE;
    void backend.stop(true);
  });
}
