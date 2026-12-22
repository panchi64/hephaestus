import { createMemo, type Accessor } from "solid-js";
import {
  refreshEndpoints,
  refreshRoles,
  useEndpoints,
  useRoles,
} from "~/lib/stores/models";

/** The reads every model assignment rests on, for a `Resource` to wait for: without
 *  them an unread role would look like an unset one. */
export function useModelReads(): {
  ready: Accessor<boolean>;
  retry: () => void;
} {
  const endpoints = useEndpoints();
  const roles = useRoles();
  // Both are read, so the memo waits on, and fails with, either.
  const ready = createMemo(() => {
    const read = [endpoints(), roles()];
    return read.length > 0;
  });
  return {
    ready,
    retry: () => {
      refreshEndpoints();
      refreshRoles();
    },
  };
}
