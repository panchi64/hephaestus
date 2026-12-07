import { createSignal, onCleanup, untrack } from "solid-js";
import { watchScrollIntent } from "./scrollIntent";
import { nextPinned } from "./transcriptScrollRules";

/** Within this many pixels of the end, the view counts as at the bottom. */
const AT_END_PX = 4;

export interface StickToBottom {
  ref: (el: HTMLDivElement) => void;
  /** `ref` for the content inside the scroller; its growth is what the follow tracks. */
  contentRef: (el: HTMLElement) => void;
  onScroll: () => void;
  pinned: () => boolean;
  jump: () => void;
}

/**
 * A live log's scroll: it opens at the end and follows new output until the operator
 * scrolls up, and following resumes once they scroll back to the end. The main
 * transcript's richer behavior (seating a send, anchoring) is `transcriptScroll.ts`.
 */
export function createStickToBottom(): StickToBottom {
  let scrollEl: HTMLDivElement | undefined;
  let operating: () => boolean = () => false;
  let lastTop = 0;
  let lastHeight = 0;
  const [pinned, setPinned] = createSignal(true);
  const observers: { disconnect: () => void }[] = [];
  onCleanup(() => observers.forEach((o) => o.disconnect()));

  const toEnd = () => {
    if (!scrollEl) return;
    scrollEl.scrollTop = scrollEl.scrollHeight;
    lastTop = scrollEl.scrollTop;
    lastHeight = scrollEl.scrollHeight;
  };

  return {
    ref: (el) => {
      scrollEl = el;
      const intent = watchScrollIntent(el);
      operating = intent.operating;
      observers.push(intent);
    },
    contentRef: (el) => {
      const observer = new ResizeObserver(() => {
        if (untrack(pinned)) toEnd();
      });
      observer.observe(el);
      observers.push(observer);
    },
    onScroll: () => {
      if (!scrollEl) return;
      const { scrollTop: top, scrollHeight: height, clientHeight } = scrollEl;
      const atEnd = height - top - clientHeight <= AT_END_PX;
      setPinned(
        atEnd ||
          nextPinned({
            pinned: untrack(pinned),
            operator: operating(),
            lastTop,
            lastHeight,
            top,
            height,
          }),
      );
      lastTop = top;
      lastHeight = height;
    },
    pinned,
    jump: () => {
      setPinned(true);
      toEnd();
    },
  };
}
