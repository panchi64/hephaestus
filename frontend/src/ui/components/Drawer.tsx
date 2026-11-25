import { Show, splitProps, type JSX } from "solid-js";
import { Portal } from "solid-js/web";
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
  const [local] = splitProps(props, [
    "open",
    "onClose",
    "title",
    "meta",
    "side",
    "footer",
    "class",
    "children",
  ]);
  return (
    <Show when={local.open}>
      <Portal>
        <div
          class="fixed inset-0 z-50 flex bg-bg/80"
          onClick={() => local.onClose()}
        >
          <div
            role="dialog"
            aria-modal="true"
            class={cx(
              "flex h-full w-full max-w-sm flex-col bg-surface shadow-2",
              local.side === "left" ? "mr-auto" : "ml-auto",
              local.class,
            )}
            onClick={(e) => e.stopPropagation()}
          >
            <Show when={local.title}>
              <header class="flex items-center justify-between gap-4 px-4 pt-4 pb-2">
                <Text variant="label" tone="bright">
                  {local.title}
                </Text>
                <div class="flex items-center gap-2">
                  <Show when={local.meta}>{local.meta}</Show>
                  <button
                    type="button"
                    onClick={() => local.onClose()}
                    aria-label="Close"
                    class="text-dim transition-colors hover:text-bright"
                  >
                    <Icon name="close" size={14} />
                  </button>
                </div>
              </header>
            </Show>
            <div class="scrollbar-thin min-h-0 flex-1 overflow-auto p-4">
              {local.children}
            </div>
            <Show when={local.footer}>
              <footer class="flex items-center justify-end gap-2 px-4 pt-2 pb-4">
                {local.footer}
              </footer>
            </Show>
          </div>
        </div>
      </Portal>
    </Show>
  );
}
