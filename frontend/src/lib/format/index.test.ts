import { describe, expect, it } from "bun:test";
import {
  bytes,
  compactCount,
  contextWindow,
  duration,
  plural,
  usd,
} from "./index";

describe("unit boundaries", () => {
  it.each([
    [999.7, "999ms"],
    [1000, "1.0s"],
    [2900, "2.9s"],
    [59_960, "59.9s"],
    [60_000, "1m0s"],
    [3_599_999, "59m59s"],
    [3_600_000, "1h00m"],
  ])("duration(%d) is %s", (ms, text) => {
    expect(duration(ms)).toBe(text);
  });

  it.each([
    [999, false, "999"],
    [1000, false, "1.0K"],
    [9949, false, "9.9K"],
    [9999, false, "10K"],
    [999_499, false, "999K"],
    [999_500, false, "1.0M"],
    [999_949, true, "999.9K"],
    [999_960, true, "1.0M"],
  ])("compactCount(%i, %p) is %s", (n, precise, text) => {
    expect(compactCount(n, precise)).toBe(text);
  });

  it.each([
    [1023, "1023 B"],
    [1024, "1.0 KB"],
    [1_048_524, "1023.9 KB"],
    [1_048_575, "1.0 MB"],
    [1_073_741_823, "1.0 GB"],
  ])("bytes(%i) is %s", (n, text) => {
    expect(bytes(n)).toBe(text);
  });

  it.each([
    [999, "999"],
    [1000, "1K"],
    [1023, "1023"],
    [1_023_999, "1M"],
  ])("contextWindow(%i) is %s", (tokens, text) => {
    expect(contextWindow(tokens)).toBe(text);
  });

  it("moves to cents when a sub-dollar amount rounds up to one", () => {
    expect(usd(0.9996)).toBe("$1.00");
  });
});

describe("contextWindow", () => {
  it.each([
    [512, "512"],
    [2048, "2K"],
    [4096, "4K"],
    [8192, "8K"],
    [16_384, "16K"],
    [32_768, "32K"],
    [65_536, "64K"],
    [128_000, "128K"],
    [131_072, "128K"],
    [200_000, "200K"],
    [262_144, "256K"],
    [512_000, "512K"],
    [1_000_000, "1M"],
    [1_047_576, "1M"],
    [1_048_576, "1M"],
    [1_500_000, "1.5M"],
    [2_000_000, "2M"],
    [2_097_152, "2M"],
  ])("prints %i as %s", (tokens, text) => {
    expect(contextWindow(tokens)).toBe(text);
  });
});

describe("plural", () => {
  it("agrees the noun with the count, zero included", () => {
    expect(plural(1, "source")).toBe("1 source");
    expect(plural(0, "topic")).toBe("0 topics");
    expect(plural(4, "origin")).toBe("4 origins");
  });

  it("takes an irregular plural when given one", () => {
    expect(plural(2, "match", "matches")).toBe("2 matches");
    expect(plural(1, "match", "matches")).toBe("1 match");
  });
});

describe("usd", () => {
  it("shows a tenth of a cent below a dollar and cents above", () => {
    expect(usd(0.0042)).toBe("$0.004");
    expect(usd(12.345)).toBe("$12.35");
  });

  it("keeps the sign of a saving that cost money", () => {
    expect(usd(-0.03)).toBe("−$0.030");
  });
});
