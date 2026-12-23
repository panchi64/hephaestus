import { expect, test } from "bun:test";
import { createFrameSplitter, parseFrame } from "./frame";

const bytes = (text: string): Uint8Array => new TextEncoder().encode(text);

test("a frame's data is decoded with or without an id or an event name", () => {
  expect(parseFrame<unknown>('id: 7\ndata: {"seq":7}')).toEqual({
    event: undefined,
    data: { seq: 7 },
  });
  expect(parseFrame<unknown>('event: threads\ndata: {"version":1}')).toEqual({
    event: "threads",
    data: { version: 1 },
  });
  expect(parseFrame<unknown>('data:{"a":1}')?.data).toEqual({ a: 1 });
});

test("data over several lines is joined by a newline", () => {
  expect(parseFrame<unknown>('data: {"a":\ndata: 1}')?.data).toEqual({ a: 1 });
  // A newline inside a JSON string is not JSON, so this shows what joined them.
  expect(parseFrame<unknown>('data: "a\ndata: b"')).toBeNull();
});

test("a comment, a frame with no data and broken JSON are nothing", () => {
  for (const frame of [": ping", "", "event: threads", "data: {", "data: null"])
    expect(parseFrame<unknown>(frame)).toBeNull();
  expect(parseFrame<unknown>(": ping\ndata: 1")?.data).toBe(1);
});

test("a chunk gives up the frames it completes and keeps the rest", () => {
  const split = createFrameSplitter();
  expect(split(bytes("data: 1\n\ndata: 2\n\nda"))).toEqual([
    "data: 1",
    "data: 2",
  ]);
  expect(split(bytes("ta: 3\n"))).toEqual([]);
  expect(split(bytes("\n"))).toEqual(["data: 3"]);
});

test("CRLF lines split alike wherever the chunks fall", () => {
  const text = 'event: threads\r\ndata: {"v":"é"}\r\n\r\n: ping\r\n\r\n';
  const whole = ['event: threads\ndata: {"v":"é"}', ": ping"];
  expect(createFrameSplitter()(bytes(text))).toEqual(whole);
  const split = createFrameSplitter();
  expect(
    Array.from(bytes(text)).flatMap((byte) => split(Uint8Array.of(byte))),
  ).toEqual(whole);
});
