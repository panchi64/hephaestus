import { afterAll, beforeEach, expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { loadDraft, saveDraft } from "./composerDraft";
import type { ComposerProps } from "./types";
import { createComposerDraft } from "./useComposerDraft";
import { createComposerSend } from "./useComposerSend";

const realStorage = globalThis.localStorage;
const stored = new Map<string, string>();

beforeEach(() => {
  stored.clear();
  Object.assign(globalThis, {
    localStorage: {
      getItem: (k: string) => stored.get(k) ?? null,
      setItem: (k: string, v: string) => stored.set(k, v),
      removeItem: (k: string) => stored.delete(k),
    },
  });
});

afterAll(() => {
  Object.assign(globalThis, { localStorage: realStorage });
});

function mount(onSend: ComposerProps["onSend"]) {
  const mounted = createRoot((unmount) => {
    const props: ComposerProps = { storageKey: "home", onSend };
    const [text, setText] = createSignal("");
    createComposerDraft(props, text, setText, () => undefined);
    const { submit } = createComposerSend({
      props,
      text,
      setText,
      items: () => [],
      field: () => undefined,
      announce: () => {},
    });
    return { submit, text, unmount };
  });
  flush();
  return mounted;
}

test("a message that takes the operator off the page leaves no draft behind", () => {
  saveDraft("home", "mend the roof");
  let left = false;
  const composer = mount(() => {
    composer.unmount();
    left = true;
  });
  expect(composer.text()).toBe("mend the roof");
  composer.submit();
  flush();
  expect(left).toBe(true);
  expect(loadDraft("home")).toBe("");
});

// The preload fails this if the send reads a signal inside the effect that lets it go.
for (const left of [false, true])
  test(`a send held for an upload ${left ? "is called off by a switch" : "goes once the file lands"}`, async () => {
    const [status, setStatus] = createSignal<"uploading" | "ready">(
      "uploading",
    );
    const [key, setKey] = createSignal("home");
    const files = () => [
      { id: "u1", name: "a.png", status: status(), kbExcluded: false },
    ];
    const sent: string[] = [];
    const { submit, unmount } = createRoot((end) => {
      const [text, setText] = createSignal("look at this");
      const props: ComposerProps = {
        get storageKey() {
          return key();
        },
        onSend: (said) => void sent.push(`${said}:${files()[0].status}`),
      };
      const send = createComposerSend({
        props,
        text,
        setText,
        items: files,
        field: () => undefined,
        announce: () => {},
      });
      return { submit: send.submit, unmount: end };
    });
    flush();
    submit();
    flush();
    expect(sent).toEqual([]);

    setStatus("ready");
    if (left) setKey("elsewhere");
    flush();
    await Promise.resolve();
    flush();
    expect(sent).toEqual(left ? [] : ["look at this:ready"]);
    unmount();
  });

for (const status of ["ready", "uploading"] as const)
  test(`Stop ${status === "ready" ? "sends the correction with its file" : "keeps a correction whose file isn't ready"}`, () => {
    const stops: unknown[][] = [];
    let cleared = 0;
    const { stop, text, unmount } = createRoot((end) => {
      const [text, setText] = createSignal("use this instead");
      const send = createComposerSend({
        props: {
          streaming: true,
          onSend: () => {},
          onStop: (...args) => void stops.push(args),
          attachments: { clear: () => cleared++ } as never,
        },
        text,
        setText,
        items: () => [{ id: "u1", name: "a.png", status, kbExcluded: false }],
        field: () => undefined,
        announce: () => {},
      });
      return { stop: send.stop, text, unmount: end };
    });
    flush();
    stop();
    flush();
    const goes = status === "ready";
    expect(stops).toEqual([goes ? ["use this instead", ["u1"]] : [undefined]]);
    expect(text()).toBe(goes ? "" : "use this instead");
    expect(cleared).toBe(goes ? 1 : 0);
    unmount();
  });

test("a refused message is back in the field and in storage", async () => {
  saveDraft("home", "mend the roof");
  const composer = mount(() => Promise.resolve(false));
  composer.submit();
  flush();
  expect(loadDraft("home")).toBe("");
  await Promise.resolve();
  flush();
  expect(composer.text()).toBe("mend the roof");
  expect(loadDraft("home")).toBe("mend the roof");
  composer.unmount();
});
