import { describe, expect, it } from "bun:test";
import { createSerialEdits } from "./serialEdits";

/** A server whose writes answer only when the test says so. */
function server(initial: string[]) {
  let held = initial;
  const open: { land: () => void; refuse: () => void }[] = [];
  const change = createSerialEdits<string[]>(
    async () => held,
    (next) =>
      new Promise((resolve, reject) => {
        open.push({
          land: () => {
            held = next;
            resolve();
          },
          refuse: () => reject(new Error("refused")),
        });
      }),
  );
  /** Waits for the next write to be sent; only one is ever open. */
  const sent = async () => {
    await Bun.sleep(0);
    expect(open).toHaveLength(1);
    return open.shift()!;
  };
  return { change, sent, held: () => held };
}

const without = (id: string) => (ids: string[]) => ids.filter((x) => x !== id);

describe("createSerialEdits", () => {
  it("keeps two removals made before the first one answers", async () => {
    const { change, sent, held } = server(["1", "2", "3"]);
    const first = change(without("1"));
    const second = change(without("2"));
    (await sent()).land();
    (await sent()).land();
    await Promise.all([first, second]);
    expect(held()).toEqual(["3"]);
  });

  it("leaves a failed change out of the one queued behind it", async () => {
    const { change, sent, held } = server(["1", "2", "3"]);
    const first = change(without("1"));
    const second = change(without("2"));
    (await sent()).refuse();
    expect(first).rejects.toThrow("refused");
    (await sent()).land();
    await second;
    expect(held()).toEqual(["1", "3"]);
  });

  it("keeps the first change when the second is refused", async () => {
    const { change, sent, held } = server(["1", "2"]);
    const first = change(without("1"));
    const second = change(without("2"));
    (await sent()).land();
    await first;
    (await sent()).refuse();
    expect(second).rejects.toThrow("refused");
    expect(held()).toEqual(["2"]);
  });
});
