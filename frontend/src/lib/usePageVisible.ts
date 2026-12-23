import { createSignal, onCleanup, type Accessor } from "solid-js";

/** Whether the tab is on screen, followed for as long as the calling owner lives. */
export function usePageVisible(): Accessor<boolean> {
  const read = (): boolean => document.visibilityState === "visible";
  const [visible, setVisible] = createSignal(read());
  const follow = (): void => {
    setVisible(read());
  };
  document.addEventListener("visibilitychange", follow);
  onCleanup(() => document.removeEventListener("visibilitychange", follow));
  return visible;
}
