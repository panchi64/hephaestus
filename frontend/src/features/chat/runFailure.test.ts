import { describe, expect, test } from "bun:test";
import { ERRORED_DETAIL } from "./data/stopMarker";
import type { ChatMessage } from "./model";
import {
  carryFailure,
  failureOf,
  plainFailure,
  rememberFailure,
} from "./runFailure";

const said = (kind: string | null, message = ""): string | undefined =>
  plainFailure({ kind, message })?.said;

describe("a model's failure in plain words", () => {
  test.each([
    ["ModelAuthenticationError", "refused your API key"],
    ["ModelNotFoundError", "no model by that name"],
    ["ModelQuotaExceededError", "out of credit"],
    ["ModelRateLimitError", "limiting how many requests"],
    ["ModelContextWindowExceededError", "too long for the model"],
    ["ModelConnectionError", "couldn't be reached"],
  ])("%s", (kind, words) => {
    expect(said(kind)).toContain(words);
  });

  test("the class decides, even when the status alone would say otherwise", () => {
    expect(
      said("ModelQuotaExceededError", "status_code: 429, body: x"),
    ).toContain("out of credit");
  });

  test("a bare HTTP error is told by its status", () => {
    expect(said("ModelHTTPError", "status_code: 402, model_name: m")).toContain(
      "out of credit",
    );
    expect(said(null, "status_code: 503, model_name: m")).toContain(
      "a problem of its own",
    );
  });

  test("text that only mentions a status, or an unknown class, claims nothing", () => {
    expect(said("ValueError", "got status_code: 401 earlier")).toBeUndefined();
    expect(said("toString")).toBeUndefined();
  });
});

describe("carrying a failure across a re-read", () => {
  const row = (id: string, over: Partial<ChatMessage> = {}): ChatMessage => ({
    id,
    role: "user",
    content: "",
    createdAt: "",
    ...over,
  });
  const failure = { kind: "ModelAuthenticationError", message: "no" };

  test("it follows the marker to the row the backend put it on", () => {
    rememberFailure("a-live-9", failure);
    carryFailure(
      [row("u-live-9"), row("a-live-9", { role: "assistant" })],
      [row("n1", { blocked: true, blockedDetail: ERRORED_DETAIL })],
    );
    expect(failureOf("n1")).toEqual(failure);
  });

  test("a turn stopped for another reason is not given it", () => {
    rememberFailure("old", failure);
    carryFailure(
      [row("old")],
      [
        row("old", { blocked: true, blockedDetail: ERRORED_DETAIL }),
        row("n2", {
          blocked: true,
          blockedDetail: "cancelled by the operator",
        }),
      ],
    );
    expect(failureOf("n2")).toBeUndefined();
  });
});
