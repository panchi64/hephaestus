import { describe, expect, test } from "bun:test";
import { SEALED_TYPE, VIEW_POLICY, isHtml, sealHtml } from "./sealHtml";

describe("sealHtml", () => {
  test("puts the policy first, after a plain doctype", () => {
    const sealed = sealHtml(
      "<!DOCTYPE html><html><head></head><p>hi</p></html>",
    );
    expect(sealed.startsWith("<!doctype html><meta http-equiv")).toBe(true);
    expect(sealed).toContain(VIEW_POLICY);
    expect(sealed.endsWith("<p>hi</p></html>")).toBe(true);
  });

  test("keeps nothing of the page's own doctype ahead of the policy", () => {
    const sealed = sealHtml("<!doctype html \x1b$B><p>x</p>");
    expect(sealed.startsWith("<!doctype html><meta http-equiv")).toBe(true);
    expect(sealed).not.toContain("\x1b");
  });

  test("frames as UTF-8 so a page's own charset can't hide the policy", () => {
    expect(SEALED_TYPE).toBe("text/html; charset=utf-8");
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
