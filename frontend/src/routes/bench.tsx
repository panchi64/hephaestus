import { For, Show, createSignal, createStore, onSettled } from "solid-js";
import type { JSX } from "@solidjs/web";
import { DEV } from "~/lib/config";
import { MessageItem } from "~/features/chat/components/MessageItem";
import type { ChatMessage, TextBlock } from "~/features/chat/model";

/**
 * Transcript scroll bench: a dev-only harness on a synthetic thread.
 * The route sits outside `RequireAuth` and `AppShell` so a profiler can load it with no backend.
 * The scroll container's classes are copied from `TranscriptView`, which would drag in the room.
 *
 *   ?mode=settled  history render
 *   ?mode=streamed a driver streams each answer, exercising the per-character reveal
 *   &n=40          turn pairs
 *   &cv=1          content-visibility on every turn but the last two
 *   &auto=1        run `compare()` as soon as the page is actually on screen
 *   &cps=300       characters per second the timed driver streams at
 *   &legibility=0  drop `text-rendering: optimizeLegibility`
 *
 * Driven from the console (or a devtools protocol client) via `window.__bench`.
 */

/** Same reading measure as the room — `ChatRoomScreen`'s `MEASURE`. */
const MEASURE = "mx-auto w-full max-w-4xl";

/** Never contained: `transcriptScroll` measures from the bottom, so an estimated tail height
 *  corrupts both following and attachment. */
const TAIL_KEEP = 2;

/** Bench only: in the product `content-visibility` clips paint, makes `scrollHeight` an estimate
 *  and blanks a frame after large programmatic scrolls, for no gain. */
const DEFER_CSS =
  "[data-bench-defer]{content-visibility:auto;contain-intrinsic-size:auto 240px}";

const PROSE = `## Resolving the fence

The grammar walk does not trust the declaration — it *checks* it. Every path the
command names is resolved against the worktree root, and a path that escapes it is
refused before anything else is asked. That ordering is the whole point: a question
about a command that was never going to be allowed is a question that wastes the
operator's attention.

- **workspace** — writes stay under the worktree, no egress at all
- **network** — egress to the allowed-domain list, still no host writes
- **host** — anything, and therefore always reviewed

An undeclared egress is not reviewed but denied outright, since a worktree profile
allows no domains in the first place. The reviewer never sees it.

\`\`\`python
def reach_of(cmd: Command) -> Reach:
    if any(p.escapes(root) for p in cmd.paths):
        raise Refused(cmd)
    return cmd.declared
\`\`\`

| Level  | Mutating tools | Verdict source     |
| ------ | -------------- | ------------------ |
| Plan   | withheld       | —                  |
| Manual | parked         | operator           |
| Edit   | parked         | operator           |
| Auto   | ruled on       | judge, then review |

> An act the reviewer judges unrecoverable is asked about, never refused.

The fence holds the process to the declaration at every level, so what runs can never
exceed what was declared — \`seatbelt\` on macOS, \`bubblewrap\` on Linux. There is no
list of allowed programs anywhere, and that absence is deliberate: a list is a thing
that goes stale, and a structural check is not.
`;

const REASONING = `The operator is asking about the ordering, not the mechanism. Start
from why the path check runs first, then the three reach classes, then the fence. Keep
the table — it is the part they will come back to.`;

function makeTurn(i: number): [ChatMessage, ChatMessage] {
  const user: ChatMessage = {
    id: `u${i}`,
    role: "user",
    content: `Turn ${i}: walk me through how a command's declared reach is checked before it runs, and what happens at each permission level.`,
    createdAt: new Date(Date.now() - (200 - i) * 60_000).toISOString(),
  };
  const assistant: ChatMessage = {
    id: `a${i}`,
    role: "assistant",
    content: "",
    createdAt: new Date(Date.now() - (200 - i) * 60_000 + 20_000).toISOString(),
    model: "bench",
    blocks: [
      { kind: "thinking", id: `a${i}-t`, text: REASONING },
      {
        kind: "tool",
        id: `a${i}-c1`,
        tool: {
          id: `a${i}-c1`,
          name: "code.read",
          args: "path=backend/services/sandbox/fence.py",
          detail: "backend/services/sandbox/fence.py",
          status: "ok",
          outcome: "212 lines",
          result: "def build_profile(reach: Reach) -> str:\n    ...",
        },
      },
      {
        kind: "tool",
        id: `a${i}-c2`,
        tool: {
          id: `a${i}-c2`,
          name: "code.grep",
          args: "pattern=declared_reach",
          detail: "declared_reach",
          status: "ok",
          outcome: "9 hits",
          result:
            "services/tool_sensitivity.py:88\nservices/sandbox/fence.py:41",
        },
      },
      { kind: "text", id: `a${i}-x`, text: PROSE },
    ],
  };
  return [user, assistant];
}

function flag(
  params: URLSearchParams,
  name: string,
  fallback: boolean,
): boolean {
  const raw = params.get(name);
  return raw === null ? fallback : raw !== "0" && raw !== "false";
}

/** One scroll run's result. The `dropped` bar must come from the display's refresh period: a
 *  run's own median hides uniform slowness, and a fixed 8.33ms flags jitter at 120Hz. */
interface Sample {
  /** Share of frames that took longer than 1.5 display refreshes, as a percentage. */
  dropped: number;
  /** Frames actually delivered per second over the run. */
  fps: number;
  frames: number;
  p95: number;
  p99: number;
  /** `long-animation-frame` entries: main-thread work that blocked rendering. */
  longFrames: number;
  elements: number;
  revealSpans: number;
}

/** The display's refresh period in ms, from an idle page. The median of the fastest half drops
 *  hitches without flattering the result as a minimum would. */
function measureRefresh(ms = 400): Promise<number> {
  return new Promise((resolve) => {
    const deltas: number[] = [];
    let last = performance.now();
    const start = last;
    const tick = (now: number): void => {
      deltas.push(now - last);
      last = now;
      if (now - start < ms) {
        requestAnimationFrame(tick);
        return;
      }
      const d = deltas.slice(1).sort((a, b) => a - b);
      resolve(d.length ? d[Math.floor(d.length * 0.25)] : 8.33);
    };
    requestAnimationFrame(tick);
  });
}

/** One frame's worth of an answer when the driver is stepped rather than timed —
 *  `pump()`, which has no clock to pace against. */
const CHUNK = 60;

/** Characters per second for the timed driver. The reveal paces its stagger on the gap between
 *  deltas, so judging the fade needs a rate near a real model's. */
const DEFAULT_CPS = 300;

export default function Bench(): JSX.Element {
  return (
    <Show when={DEV} fallback={<div>bench is dev-only</div>}>
      <BenchPage />
    </Show>
  );
}

function BenchPage(): JSX.Element {
  const params = new URLSearchParams(
    typeof window === "undefined" ? "" : window.location.search,
  );
  const n = Math.max(1, Math.min(400, Number(params.get("n") ?? 40)));
  const streamed = (params.get("mode") ?? "settled") === "streamed";
  // A signal so both arms run on one page load; a reload is the largest source of variance.
  const [cv, setCv] = createSignal(flag(params, "cv", false));
  const legibility = flag(params, "legibility", true);
  const cps = Math.max(
    10,
    Math.min(20_000, Number(params.get("cps") ?? DEFAULT_CPS)),
  );

  const seed = Array.from({ length: n }, (_, i) => makeTurn(i)).flat();
  // A store, like the real stream, so a delta patches one message rather than every row.
  const [messages, setMessages] = createStore<ChatMessage[]>(
    streamed
      ? seed.map((m) =>
          m.role === "assistant"
            ? {
                ...m,
                streaming: false,
                blocks: m.blocks!.map((b) =>
                  b.kind === "text" ? { ...b, text: "" } : b,
                ),
              }
            : m,
        )
      : seed,
  );

  const [ready, setReady] = createSignal(!streamed);
  // `&auto` progress, rendered in the corner.
  const [status, setStatus] = createSignal<
    "idle" | "measuring" | "done" | "interrupted"
  >("idle");
  const [result, setResult] = createSignal<Record<string, Sample> | null>(null);
  const [refresh, setRefresh] = createSignal(8.33);
  let scrollEl: HTMLDivElement | undefined;

  // One chunk of one assistant turn; false once the whole fixture has played.
  let turn = 1; // index of the first assistant message
  let cursor = 0;
  const step = (chars = CHUNK): boolean => {
    if (turn >= messages.length) {
      setReady(true);
      return false;
    }
    cursor = Math.min(PROSE.length, cursor + chars);
    const at = turn;
    const done = cursor >= PROSE.length;
    setMessages((list) => {
      const m = list[at];
      m.streaming = !done;
      const block = m.blocks?.find((b): b is TextBlock => b.kind === "text");
      if (block) block.text = PROSE.slice(0, cursor);
    });
    if (done) {
      turn += 2;
      cursor = 0;
    }
    return true;
  };

  onSettled(() => {
    if (!legibility) document.documentElement.style.textRendering = "auto";
    let raf = 0;
    if (streamed) {
      // Paced by the clock (see `DEFAULT_CPS`). rAF doesn't fire in a hidden page, so
      // `__bench.pump()` plays the same steps on microtasks.
      let owed = 0;
      let last = performance.now();
      raf = requestAnimationFrame(function frame(now) {
        owed += ((now - last) / 1000) * cps;
        last = now;
        let more = true;
        while (owed >= 1 && more) {
          const took = Math.min(CHUNK, Math.floor(owed));
          more = step(took);
          owed -= took;
        }
        raf = more ? requestAnimationFrame(frame) : 0;
      });
    }
    return () => {
      document.documentElement.style.textRendering = "";
      cancelAnimationFrame(raf);
    };
  });

  onSettled(() => {
    const api = {
      ready,
      /** Play the fixture headlessly, yielding so Solid's effects and the reveal's microtasks
       *  run. Resolves with the peak wrapper count; the final flush lands later. */
      pump: async (): Promise<number> => {
        const cap = messages.length * Math.ceil(PROSE.length / CHUNK) + 8;
        // Sampled here: an outside poll races the final flush and can read zero wrappers.
        let peak = 0;
        for (let i = 0; i < cap; i++) {
          if (!step()) return peak;
          await new Promise<void>((r) => queueMicrotask(r));
          await new Promise<void>((r) => queueMicrotask(r));
          peak = Math.max(
            peak,
            document.querySelectorAll(".heph-token-in").length,
          );
        }
        throw new Error("bench: pump did not finish");
      },
      /** Cost in ms of a forced style recalc and layout; works in a hidden tab, unlike `run`.
       *  It misses raster cost, so `run` stays the headline number. */
      layout: (iterations = 30): { mean: number; p95: number } => {
        if (!scrollEl) throw new Error("bench: no scroll container");
        const el = scrollEl;
        const samples: number[] = [];
        for (let i = 0; i < iterations; i++) {
          el.style.paddingRight = i % 2 ? "1px" : "0px";
          const t = performance.now();
          void el.scrollHeight;
          samples.push(performance.now() - t);
        }
        el.style.paddingRight = "";
        samples.sort((a, b) => a - b);
        const mean = samples.reduce((a, b) => a + b, 0) / samples.length;
        return {
          mean: Math.round(mean * 100) / 100,
          p95:
            Math.round(samples[Math.floor(samples.length * 0.95)] * 100) / 100,
        };
      },
      setCv,
      /** Four arms on one page load: with and without leaked reveal spans, each with and
       *  without deferral. The leak arms run first and their spans are removed after. */
      compare: async (ms = 2500) => {
        const refresh = await measureRefresh();
        setRefresh(refresh);
        const pass = async (on: boolean) => {
          setCv(on);
          await new Promise<void>((r) => requestAnimationFrame(() => r()));
          // Discarded warm-up: a first scroll pays one-off raster and image-decode costs.
          if (!(await api.run(700, refresh))) return null;
          return api.run(ms, refresh);
        };
        api.rewrap();
        const leaked = await pass(false);
        const leakedDeferred = leaked ? await pass(true) : null;
        // Only the injected spans; `.heph-token-in` would also match live wrappers.
        document.querySelectorAll("[data-bench-span]").forEach((el) => {
          el.replaceWith(document.createTextNode(el.textContent ?? ""));
        });
        scrollEl?.normalize();
        const clean = leakedDeferred ? await pass(false) : null;
        const cleanDeferred = clean ? await pass(true) : null;
        setCv(flag(params, "cv", false));
        return leaked && leakedDeferred && clean && cleanDeferred
          ? { leaked, leakedDeferred, clean, cleanDeferred }
          : null;
      },
      /** Inject per-character reveal spans as a leak would leave them, about 280 per answer.
       *  Their finished `animation-delay` matters: a filled animation is retained state. */
      rewrap: (perAnswer = 280): number => {
        let made = 0;
        document.querySelectorAll(".heph-prose").forEach((prose) => {
          const walker = document.createTreeWalker(prose, NodeFilter.SHOW_TEXT);
          const texts: Text[] = [];
          for (let n = walker.nextNode(); n; n = walker.nextNode())
            texts.push(n as Text);
          let budget = perAnswer;
          // Backwards from the end, where leaked wrappers concentrate.
          for (let i = texts.length - 1; i >= 0 && budget > 0; i--) {
            const node = texts[i];
            if (!node.parentNode || node.data.length === 0) continue;
            const take = Math.min(budget, node.data.length);
            const cut = node.data.length - take;
            const frag = document.createDocumentFragment();
            if (cut > 0)
              frag.appendChild(
                document.createTextNode(node.data.slice(0, cut)),
              );
            for (let c = cut; c < node.data.length; c++) {
              const span = document.createElement("span");
              span.className = "heph-token-in";
              // Tagged so cleanup removes only these, not a live stream's wrappers.
              span.dataset.benchSpan = "";
              span.style.setProperty("--token-reveal-ms", "320ms");
              span.style.animationDelay = "-9999ms";
              span.textContent = node.data[c];
              frag.appendChild(span);
            }
            node.parentNode.replaceChild(frag, node);
            budget -= take;
            made += take;
          }
        });
        return made;
      },
      counts: () => ({
        elements: document.getElementsByTagName("*").length,
        revealSpans: document.querySelectorAll(".heph-token-in").length,
      }),
      /** Scroll at a fixed velocity for `ms`; a late rAF callback is a dropped frame. */
      run: (ms = 5000, refresh = 8.33, velocity = 40): Promise<Sample | null> =>
        new Promise((resolve) => {
          if (!scrollEl) throw new Error("bench: no scroll container");
          const el = scrollEl;
          el.scrollTop = 0;
          const deltas: number[] = [];
          let longFrames = 0;
          const obs =
            "PerformanceObserver" in window
              ? new PerformanceObserver((l) => {
                  longFrames += l.getEntries().length;
                })
              : null;
          try {
            obs?.observe({ type: "long-animation-frame", buffered: false });
          } catch {
            // Not every Chromium build exposes LoAF; the rAF deltas stand alone.
          }
          let last = performance.now();
          const start = last;
          const tick = (now: number): void => {
            // Abort when hidden: the gap would otherwise count as one dropped frame.
            if (document.visibilityState !== "visible") {
              obs?.disconnect();
              resolve(null);
              return;
            }
            deltas.push(now - last);
            last = now;
            el.scrollTop += velocity;
            if (el.scrollTop + el.clientHeight >= el.scrollHeight - 1)
              el.scrollTop = 0;
            if (now - start < ms) {
              requestAnimationFrame(tick);
              return;
            }
            obs?.disconnect();
            // Drop the first delta: it carries the gap since the last unrelated frame.
            const d = deltas.slice(1).sort((a, b) => a - b);
            const at = (q: number) =>
              Math.round(d[Math.floor(d.length * q)] * 100) / 100;
            resolve({
              frames: d.length,
              fps: Math.round((d.length / (now - start)) * 1000),
              dropped:
                Math.round(
                  (d.filter((x) => x > refresh * 1.5).length / d.length) * 1000,
                ) / 10,
              p95: at(0.95),
              p99: at(0.99),
              longFrames,
              elements: document.getElementsByTagName("*").length,
              revealSpans: document.querySelectorAll(".heph-token-in").length,
            });
          };
          requestAnimationFrame(tick);
        }),
    };
    Object.assign(window, { __bench: api });

    // `&auto=1` starts the comparison once the page is visible; hidden pages get no frames.
    if (!params.get("auto")) return undefined;
    let running = false;
    let settled = false;
    const stop = () => document.removeEventListener("visibilitychange", armed);
    const armed = () => {
      if (settled || running || document.visibilityState !== "visible") return;
      running = true;
      setStatus("measuring");
      void api.compare().then((result) => {
        running = false;
        // Null means the page was hidden mid-run, so stay armed.
        setStatus(result ? "done" : "interrupted");
        if (!result) return;
        // Disarmed so a tab switch can't overwrite the result; reload to measure again.
        settled = true;
        stop();
        setResult(result);
        Object.assign(window, { __benchResult: result });
      });
    };
    document.addEventListener("visibilitychange", armed);
    armed();
    return stop;
  });

  return (
    <div class="flex h-screen flex-col bg-bg text-text">
      {/* Injected here to keep experiments out of the design system's CSS. */}
      <style>{cv() ? DEFER_CSS : ""}</style>
      <Show when={status() !== "idle"}>
        <div class="pointer-events-none fixed bottom-3 right-3 z-50 border border-line bg-raised px-3 py-2 font-mono text-micro text-dim">
          <Show
            when={result()}
            fallback={
              <span>
                {status() === "measuring"
                  ? "measuring — keep this window in front"
                  : "interrupted — bring this window back in front"}
              </span>
            }
          >
            {(r) => (
              <div class="flex flex-col gap-0.5">
                <span class="text-bright">
                  display {Math.round((1000 / refresh()) * 10) / 10}Hz ·{" "}
                  {refresh()}ms
                </span>
                <For each={Object.entries(r())}>
                  {([name, v]) => (
                    <span>
                      {name}: {v.fps}fps · {v.dropped}% dropped · p95 {v.p95} ·
                      p99 {v.p99} · LoAF {v.longFrames} · {v.elements} el ·{" "}
                      {v.revealSpans} spans
                    </span>
                  )}
                </For>
              </div>
            )}
          </Show>
        </div>
      </Show>
      <div ref={scrollEl} class="min-h-0 flex-1 overflow-y-auto px-4 pt-2">
        <div class={MEASURE}>
          <For each={messages}>
            {(message, i) => (
              <div
                data-bench-defer={
                  cv() && i() < messages.length - TAIL_KEEP ? "" : undefined
                }
              >
                <MessageItem message={message} />
              </div>
            )}
          </For>
        </div>
      </div>
    </div>
  );
}
