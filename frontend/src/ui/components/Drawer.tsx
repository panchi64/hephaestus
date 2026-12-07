import { Show } from "solid-js";
import { Portal, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon } from "../primitives/Icon";

export interface DrawerProps {
  open: boolean;
  onClose: () => void;
  title?: string;
  /** Right-aligned header content, shown before the close button. */
  meta?: JSX.Element;
  /** Edge the drawer slides from. Default right. */
  side?: "left" | "right";
  footer?: JSX.Element;
  class?: string;
  children: JSX.Element;
}

/** Side panel over a dim backdrop. Appears instantly. */
export function Drawer(props: DrawerProps): JSX.Element {
  return (
    <Show when={props.open}>
      <Portal>
        <div
          class="fixed inset-0 z-50 flex bg-bg/80"
          onClick={() => props.onClose()}
        >
          <div
            role="dialog"
            aria-modal="true"
            class={cx(
              "flex h-full w-full max-w-sm flex-col bg-surface shadow-2",
              props.side === "left" ? "mr-auto" : "ml-auto",
              props.class,
            )}
            onClick={(e) => e.stopPropagation()}
          >
            <Show when={props.title}>
              <header class="flex items-center justify-between gap-4 px-4 pt-4 pb-2">
                <Text variant="label" tone="bright">
                  {props.title}
                </Text>
                <div class="flex items-center gap-2">
                  <Show when={props.meta}>{props.meta}</Show>
                  <button
                    type="button"
                    onClick={() => props.onClose()}
                    aria-label="Close"
                    class="text-dim transition-colors hover:text-bright"
                  >
                    <Icon name="close" size={14} />
                  </button>
                </div>
              </header>
            </Show>
            <div class="scrollbar-thin min-h-0 flex-1 overflow-auto p-4">
              {props.children}
            </div>
            <Show when={props.footer}>
              <footer class="flex items-center justify-end gap-2 px-4 pt-2 pb-4">
                {props.footer}
              </footer>
            </Show>
          </div>
        </div>
      </Portal>
    </Show>
  );
}
