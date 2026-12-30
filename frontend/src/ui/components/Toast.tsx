import { For, Show, createSignal } from "solid-js";
import { Portal, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon } from "../primitives/Icon";

/** Transient action feedback: every action resolves to a success or error toast, which
 *  appears instantly and auto-dismisses (§6, §8). */
export type ToastTone = "nominal" | "alert" | "warn" | "info";

export interface ToastAction {
  label: string;
  onClick: () => void;
  /** The toast stays when the Private area locks. True only if neither its message nor what
   *  the action opens can be a private thread's. Required, so that is always decided. */
  outlivesLock: boolean;
}

export interface ToastOptions {
  tone?: ToastTone;
  /** A single inline action, e.g. an UNDO. Dismisses the toast on click. */
  action?: ToastAction;
  /** ms before auto-dismiss. 0 keeps it until dismissed manually. */
  duration?: number;
  /** The toast stays when the Private area locks. True only if its message can't be about a
   *  private thread. An `action` decides this itself, and this is then ignored. */
  outlivesLock?: boolean;
}

interface ToastItem {
  id: number;
  message: string;
  tone: ToastTone;
  action?: ToastAction;
  outlivesLock: boolean;
}

const [items, setItems] = createSignal<ToastItem[]>([]);
let seq = 0;

function dismiss(id: number): void {
  setItems((list) => list.filter((t) => t.id !== id));
}

function push(message: string, opts: ToastOptions = {}): number {
  const id = ++seq;
  const duration = opts.duration ?? 4000;
  setItems((list) => [
    ...list,
    {
      id,
      message,
      tone: opts.tone ?? "nominal",
      action: opts.action,
      outlivesLock: (opts.action ?? opts).outlivesLock ?? false,
    },
  ]);
  if (duration > 0) setTimeout(() => dismiss(id), duration);
  return id;
}

/** Call from anywhere, such as `toast.success("Saved")`; needs one `<Toaster/>` at the
 *  app root. */
export const toast = {
  show: push,
  success: (m: string, o: ToastOptions = {}) =>
    push(m, { ...o, tone: "nominal" }),
  error: (m: string, o: ToastOptions = {}) => push(m, { ...o, tone: "alert" }),
  warn: (m: string, o: ToastOptions = {}) => push(m, { ...o, tone: "warn" }),
  info: (m: string, o: ToastOptions = {}) => push(m, { ...o, tone: "info" }),
  dismiss,
  clear: (): void => {
    setItems([]);
  },
  /** Takes away every toast that could name something a lock hides. */
  clearForLock: (): void => {
    setItems((list) => list.filter((t) => t.outlivesLock));
  },
};

/** The messages on screen, oldest first. */
export const toastMessages = (): string[] => items().map((t) => t.message);

const toneText: Record<ToastTone, string> = {
  nominal: "text-nominal",
  alert: "text-alert",
  warn: "text-warn",
  info: "text-info",
};

/** Stacked toast outlet. Mount once at the root so toasts are reachable from
 *  every surface (app + auth). */
export function Toaster(): JSX.Element {
  return (
    <Portal>
      <div class="pointer-events-none fixed top-4 left-1/2 z-[60] flex w-80 max-w-[calc(100vw-2rem)] -translate-x-1/2 flex-col gap-2">
        <For each={items()}>
          {(t) => (
            <div
              role="status"
              aria-live="polite"
              class={cx(
                "heph-rise pointer-events-auto flex items-stretch bg-surface shadow-2",
                toneText[t.tone],
              )}
            >
              <span class="w-0.5 shrink-0 bg-current" aria-hidden="true" />
              <div class="flex min-w-0 flex-1 items-start gap-2 px-3 py-2">
                <Text
                  variant="body"
                  tone="bright"
                  class="min-w-0 flex-1 break-words"
                >
                  {t.message}
                </Text>
                <Show when={t.action}>
                  <button
                    type="button"
                    class="shrink-0 text-label font-mono font-medium text-current hover:text-bright"
                    onClick={() => {
                      t.action!.onClick();
                      dismiss(t.id);
                    }}
                  >
                    {t.action!.label}
                  </button>
                </Show>
                <button
                  type="button"
                  aria-label="Dismiss"
                  class="shrink-0 text-dim transition-colors hover:text-bright"
                  onClick={() => dismiss(t.id)}
                >
                  <Icon name="close" size={12} />
                </button>
              </div>
            </div>
          )}
        </For>
      </div>
    </Portal>
  );
}
