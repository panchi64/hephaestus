import { afterEach, beforeEach, expect, test } from "bun:test";
import { api, setExpireHandler } from "./client";
import { clearToken, getToken, setToken } from "./token";

const realFetch = globalThis.fetch;
let asked: Request[] = [];
let expired = 0;

function answer(response: Response): void {
  globalThis.fetch = Object.assign(
    (input: string | URL | Request, init?: RequestInit) => {
      asked.push(new Request(input, init));
      return Promise.resolve(response);
    },
    { preconnect: realFetch.preconnect },
  );
}

beforeEach(() => {
  asked = [];
  expired = 0;
  setToken("t0ken");
  setExpireHandler(() => {
    expired += 1;
  });
});
afterEach(() => {
  globalThis.fetch = realFetch;
  setExpireHandler(() => {});
  clearToken();
});

test("postForResponse sends JSON with the token and returns the bytes untouched", async () => {
  // Not valid UTF-8, so a trip through text would show.
  const bytes = new Uint8Array([123, 0, 255, 254, 125]);
  answer(new Response(bytes, { headers: { "X-About": "it" } }));

  const response = await api.postForResponse("/file", { name: "a" });

  expect(response.headers.get("X-About")).toBe("it");
  expect(new Uint8Array(await response.arrayBuffer())).toEqual(bytes);
  const [request] = asked;
  expect(request.method).toBe("POST");
  expect(request.headers.get("authorization")).toBe("Bearer t0ken");
  expect(request.headers.get("content-type")).toBe("application/json");
  expect(await request.json()).toEqual({ name: "a" });
});

test("a refused postForResponse carries the backend's detail", async () => {
  answer(Response.json({ detail: "Leave out Uploads." }, { status: 413 }));
  const error: unknown = await api.postForResponse("/file").catch((e) => e);
  expect(error).toMatchObject({ status: 413, detail: "Leave out Uploads." });
  expect(getToken()).toBe("t0ken");
  expect(expired).toBe(0);
});

test.each([401, 423])(
  "a %i ends the session for every kind of request",
  async (status) => {
    const requests = [
      () => api.postForResponse("/file"),
      () => api.getBlob("/file"),
      () => api.get("/thing"),
      () => api.postForm("/thing", new FormData()),
    ];
    for (const [sent, request] of requests.entries()) {
      setToken("t0ken");
      answer(Response.json({ detail: "locked" }, { status }));
      const error: unknown = await request().catch((e) => e);
      expect(error).toMatchObject({ status, detail: "locked" });
      expect(getToken()).toBeNull();
      expect(expired).toBe(sent + 1);
    }
  },
);

test("the other verbs send and read as they always have", async () => {
  answer(new Response(null, { status: 204 }));
  expect(await api.del("/thing")).toBeUndefined();
  answer(Response.json({ ok: true }));
  expect(
    await api.post<{ ok: boolean }>(
      "/thing",
      { a: 1 },
      { headers: { "X-Window": "w" } },
    ),
  ).toEqual({ ok: true });
  answer(Response.json({ ok: true }));
  await api.postForm("/thing", new FormData());

  const [del, post, form] = asked;
  expect(del.method).toBe("DELETE");
  expect(del.headers.get("content-type")).toBeNull();
  expect(post.headers.get("x-window")).toBe("w");
  expect(post.headers.get("content-type")).toBe("application/json");
  // The browser writes the boundary itself.
  expect(form.headers.get("content-type")).toStartWith("multipart/form-data;");
});
