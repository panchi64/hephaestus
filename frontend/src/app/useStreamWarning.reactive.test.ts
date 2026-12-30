import { expect, jest, test } from "bun:test";
import { createRoot, flush } from "solid-js";
import { CROWDED_AT, countStream } from "~/lib/stream/streamCount";
import { toast } from "~/ui";
import { toastMessages } from "~/ui/components/Toast";
import { fakeLocks, passTime, stubGlobals } from "../../test/fakePage";
import { useStreamWarning } from "./useStreamWarning";

test("the warning is up exactly while the browser is short of connections", async () => {
  const held: { name: string }[] = [];
  const restore = stubGlobals({ navigator: { locks: fakeLocks(held) } });
  jest.useFakeTimers();
  // Other files' tests leave toasts behind.
  toast.clear();
  flush();
  const end = createRoot((dispose) => {
    useStreamWarning();
    return dispose;
  });
  const others = (): void => {
    for (let i = 0; i < CROWDED_AT.http; i++)
      held.push({ name: "heph.stream.http" });
  };
  try {
    for (let round = 0; round < 2; round++) {
      others();
      const release = countStream("http");
      await passTime(2_000);
      expect(toastMessages()).toHaveLength(1);
      toast.clearForLock();
      flush();
      expect(toastMessages()).toHaveLength(1);

      held.length = 0;
      release();
      await passTime(2_000);
      expect(toastMessages()).toEqual([]);
    }
  } finally {
    end();
    jest.useRealTimers();
    restore();
  }
});
