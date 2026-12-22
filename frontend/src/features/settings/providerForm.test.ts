import { expect, test } from "bun:test";
import { BLANK_PROVIDER, parseProvider } from "./providerForm";

test("splits the engines and keeps the stored key when none is typed", () => {
  expect(
    parseProvider({
      ...BLANK_PROVIDER,
      name: " mine ",
      baseUrl: "http://x",
      engines: "google, ,brave",
    }),
  ).toEqual({
    name: "mine",
    baseUrl: "http://x",
    enabled: true,
    engines: ["google", "brave"],
    params: {},
  });
});

test("refuses params that aren't a JSON object", () => {
  for (const params of ["[1]", "nope", "null"])
    expect(parseProvider({ ...BLANK_PROVIDER, params })).toBeNull();
});
