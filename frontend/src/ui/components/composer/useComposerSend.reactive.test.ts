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
