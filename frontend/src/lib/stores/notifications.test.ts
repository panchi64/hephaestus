import { afterAll, beforeAll, describe, expect, spyOn, test } from "bun:test";
import type { Notification } from "~/lib/stream/notificationEvents";
import {
  isUnread,
  markConversationRead,
  retryNotifications,
  setPrivateAreaOpen,
  startNotifications,
  stopNotifications,
  useNotifications,
} from "./notifications";

function make(id: string, conversationId: string | null): Notification {
  return {
    id,
    kind: "run_completed",
    title: id,
    body: null,
    conversationId,
    runId: null,
    createdAt: new Date(2026, 9, 17, 12, Number(id.slice(1))).toISOString(),
    readAt: null,
    resolvedAt: null,
    private: false,
  };
}

const page = {
  items: [
    make("n5", "c1"),
    make("n4", "c2"),
    make("n3", "c1"),
    make("n2", "c1"),
    make("n1", null),
  ],
  unreadCount: 5,
};

const fetchSpy = spyOn(globalThis, "fetch");
afterAll(() => fetchSpy.mockRestore());

/** The live stream, which says nothing and ends with the feed. */
const quietStream = (init?: RequestInit): Promise<Response> =>
  new Promise((_, reject) => {
    init?.signal?.addEventListener("abort", () =>
      reject(new DOMException("aborted", "AbortError")),
    );
  });

describe("a change that fails after the lock changed", () => {
  const rows = [
    { ...make("n4", "p"), private: true },
    make("n3", "c1"),
    make("n2", "c1"),
  ];
  let open = true;
  let fail = (): void => {};

  const shown = (): Notification[] => rows.filter((n) => open || !n.private);
  const until = async (landed: () => boolean): Promise<void> => {
    for (let i = 0; i < 200 && !landed(); i++) await Bun.sleep(1);
    expect(landed()).toBe(true);
  };
  const setOpen = async (next: boolean): Promise<void> => {
    open = next;
    const before = reads;
    setPrivateAreaOpen(next);
    await until(() => reads > before);
    await Bun.sleep(2);
  };
  let reads = 0;

  beforeAll(async () => {
    fetchSpy.mockImplementation(
      Object.assign(
        (input: RequestInfo | URL, init?: RequestInit) => {
          if (String(input).endsWith("/notifications/stream"))
            return quietStream(init);
          if (init?.method === "POST")
            return new Promise<Response>((resolve) => {
              fail = () => resolve(new Response(null, { status: 500 }));
            });
          reads++;
          const items = shown();
          return Promise.resolve(
            Response.json({ items, unreadCount: items.length }),
          );
        },
        { preconnect: () => {} },
      ),
    );
    setPrivateAreaOpen(true);
    startNotifications();
    await until(() => useNotifications().items.length === 3);
  });

  afterAll(stopNotifications);

  const { markRead, dismiss, markAllRead } = useNotifications();
  for (const [name, act] of [
    ["mark read", () => markRead(["n3", "n4"])],
    ["dismiss", () => dismiss(["n3"])],
    ["mark all read", () => markAllRead()],
  ] as const) {
    test(`${name}: the count is the list's own`, async () => {
      for (const changes of [[false], [true, false, true], []]) {
        const done = act();
        for (const next of changes) await setOpen(next);
        fail();
        await done;
        await Bun.sleep(5);
        const { items, unreadCount } = useNotifications();
        expect(unreadCount).toBe(shown().length);
        expect(items.map((n) => [n.id, n.readAt])).toEqual(
          shown().map((n) => [n.id, null]),
        );
      }
    });
  }

  test("one that fails after the feed stopped leaves it empty", async () => {
    const done = markAllRead();
    stopNotifications();
    fail();
    await done;
    expect(useNotifications().unreadCount).toBe(0);
  });
});

describe("a read that fails", () => {
  let refuse = true;
  const until = async (state: string): Promise<void> => {
    const now = (): string => useNotifications().latestRead.state;
    for (let i = 0; i < 200 && now() !== state; i++) await Bun.sleep(1);
    expect(now()).toBe(state);
  };

  beforeAll(() => {
    fetchSpy.mockImplementation(
      Object.assign(
        (input: RequestInfo | URL, init?: RequestInit) => {
          if (String(input).endsWith("/notifications/stream"))
            return quietStream(init);
          return Promise.resolve(
            refuse
              ? Response.json({ detail: "The vault is busy" }, { status: 500 })
              : Response.json(page),
          );
        },
        { preconnect: () => {} },
      ),
    );
  });
  afterAll(stopNotifications);

  test("keeps the backend's reason, and a retry loads the list", async () => {
    startNotifications();
    expect(useNotifications().latestRead.state).toBe("loading");
    await until("failed");
    expect(useNotifications().latestRead).toMatchObject({
      error: { detail: "The vault is busy" },
    });
    refuse = false;
    retryNotifications();
    await until("ready");
    expect(useNotifications().items).toHaveLength(5);
  });

  test("an action hands back the refusal once it is undone", async () => {
    refuse = true;
    const refused = await useNotifications().dismiss(["n1"]);
    expect(refused).toMatchObject({ error: { detail: "The vault is busy" } });
    expect(useNotifications().items).toHaveLength(5);
  });
});

test("a row is unread until it has a read time", () => {
  const row = make("n1", null);
  expect(isUnread(row)).toBe(true);
  expect(isUnread({ ...row, readAt: row.createdAt })).toBe(false);
});

describe("markConversationRead", () => {
  const posted: string[] = [];

  beforeAll(async () => {
    fetchSpy.mockImplementation(
      Object.assign(
        (input: RequestInfo | URL, init?: RequestInit) => {
          const url = String(input);
          if (url.endsWith("/notifications/stream")) return quietStream(init);
          if (init?.method === "POST") {
            posted.push(url);
            return Promise.resolve(new Response(null, { status: 204 }));
          }
          return Promise.resolve(Response.json(page));
        },
        { preconnect: () => {} },
      ),
    );
    startNotifications();
    for (let i = 0; i < 200 && useNotifications().items.length === 0; i++)
      await Bun.sleep(5);
  });

  afterAll(stopNotifications);

  test("a backfill is not an arrival", () => {
    expect(useNotifications().lastCreated).toBeNull();
  });

  test("marks the conversation's unread rows and skips `except`", () => {
    expect(useNotifications().items).toHaveLength(5);
    const marked = markConversationRead("c1", new Set(["n3"]));
    expect(marked.toSorted()).toEqual(["n2", "n5"]);
    const { items, unreadCount } = useNotifications();
    expect(items.find((n) => n.id === "n5")?.readAt).not.toBeNull();
    expect(items.find((n) => n.id === "n3")?.readAt).toBeNull();
    expect(items.find((n) => n.id === "n4")?.readAt).toBeNull();
    expect(unreadCount).toBe(3);
  });

  test("returns nothing once the rows are read, and for an unknown conversation", () => {
    expect(markConversationRead("c1", new Set(["n3"]))).toEqual([]);
    expect(markConversationRead("nope")).toEqual([]);
  });
});
