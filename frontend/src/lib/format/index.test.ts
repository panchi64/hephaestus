import { describe, expect, it } from "bun:test";
import { contextWindow, plural, usd } from "./index";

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
