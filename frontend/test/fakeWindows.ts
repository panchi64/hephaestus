/** Stand-ins for what windows of one origin share, so one test can play several of them. */

type Grant = (lock: { name: string }) => Promise<unknown>;
interface Claim {
  grant: () => void;
  lose: () => void;
}

/** The Web Locks API for exclusive locks, with `signal` and `steal`. */
export class FakeLocks {
  /** While set, a window whose lock was stolen is not told, as when it is frozen. */
  untold: (() => void)[] | null = null;
  /** What every request is refused with, as where site storage is blocked. */
  refusal: DOMException | null = null;
  private readonly holders = new Map<string, Claim>();
  private readonly waiting = new Map<string, Claim[]>();

  request(
    name: string,
    options: { signal?: AbortSignal; steal?: boolean },
    callback: Grant,
  ): Promise<unknown> {
    if (this.refusal) return Promise.reject(this.refusal);
    return new Promise((resolve, reject) => {
      const queue = this.waiting.get(name) ?? [];
      this.waiting.set(name, queue);
      const claim: Claim = {
        grant: () => {
          this.holders.set(name, claim);
          void callback({ name })
            .then(resolve, reject)
            .finally(() => {
              if (this.holders.get(name) !== claim) return;
              this.holders.delete(name);
              queue.shift()?.grant();
            });
        },
        lose: () => reject(new DOMException("lost", "AbortError")),
      };
      if (options.steal) {
        const holder = this.holders.get(name);
        if (holder && this.untold) this.untold.push(holder.lose);
        else holder?.lose();
      }
      if (options.steal || !this.holders.has(name)) {
        claim.grant();
        return;
      }
      queue.push(claim);
      options.signal?.addEventListener("abort", () => {
        const at = queue.indexOf(claim);
        if (at < 0) return;
        queue.splice(at, 1);
        claim.lose();
      });
    });
  }
}

/** One window's end of the channel. */
export interface FakePort {
  /** While true nothing gets in or out, as when the browser has frozen the window. */
  frozen: boolean;
  /** Let out what waited, then in. */
  thaw: () => void;
}

/** A `BroadcastChannel` class whose messages arrive in a microtask, and the ports opened with
 *  it, in order. */
export function fakeChannels() {
  const ports: FakeChannel[] = [];
  class FakeChannel implements FakePort {
    onmessage: ((event: { data: unknown }) => void) | null = null;
    frozen = false;
    private closed = false;
    private readonly held: unknown[] = [];
    private readonly unsent: unknown[] = [];
    readonly name: string;
    constructor(name: string) {
      this.name = name;
      ports.push(this);
    }
    postMessage(data: unknown): void {
      if (this.frozen) {
        this.unsent.push(data);
        return;
      }
      for (const peer of ports)
        if (peer !== this && peer.name === this.name) peer.receive(data);
    }
    receive(data: unknown): void {
      if (this.frozen) this.held.push(data);
      else
        queueMicrotask(() => {
          if (!this.closed) this.onmessage?.({ data });
        });
    }
    thaw(): void {
      this.frozen = false;
      for (const data of this.unsent.splice(0)) this.postMessage(data);
      for (const data of this.held.splice(0)) this.receive(data);
    }
    close(): void {
      this.closed = true;
    }
  }
  return { BroadcastChannel: FakeChannel, ports: ports as FakePort[] };
}
