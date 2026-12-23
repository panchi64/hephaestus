import { useLocation, useSearchParams } from "@solidjs/router";
import type { Accessor } from "solid-js";

/** One query key, and the router's setter for the whole query. */
export function useSearchParam(
  key: string,
): [Accessor<string | undefined>, ReturnType<typeof useSearchParams>[1]] {
  const location = useLocation();
  const [, setParams] = useSearchParams();
  // The router's params object makes a key's memo on first read, under the router's own
  // owner, which Solid reports as RUN_WITH_ANCESTOR_OWNER when that read is in a render.
  const value = (): string | undefined =>
    new URLSearchParams(location.search).get(key) ?? undefined;
  return [value, setParams];
}
