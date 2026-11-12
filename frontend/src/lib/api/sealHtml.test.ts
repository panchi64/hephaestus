import { describe, expect, test } from "bun:test";
import { VIEW_POLICY, isHtml, sealHtml } from "./sealHtml";

describe("sealHtml", () => {
  test("puts the policy first, after the doctype", () => {
    const sealed = sealHtml(
      "<!DOCTYPE html><html><head></head><p>hi</p></html>",
    );
    expect(sealed.startsWith("<!DOCTYPE html><meta http-equiv")).toBe(true);
    expect(sealed).toContain(VIEW_POLICY);
    expect(sealed.endsWith("<p>hi</p></html>")).toBe(true);
  });

  test("puts the policy at the very start without a doctype", () => {
    expect(sealHtml("<script>fetch('x')</script>")).toStartWith(
      "<meta http-equiv",
    );
  });

  test("forbids every way out", () => {
    for (const directive of [
      "connect-src 'none'",
      "form-action 'none'",
      "frame-src 'none'",
      "default-src 'none'",
    ]) {
      expect(VIEW_POLICY).toContain(directive);
    }
  });
});

describe("isHtml", () => {
  test("knows HTML by its type", () => {
    expect(isHtml(new Blob([""], { type: "text/html; charset=utf-8" }))).toBe(
      true,
    );
    expect(isHtml(new Blob([""], { type: "image/png" }))).toBe(false);
  });
});
