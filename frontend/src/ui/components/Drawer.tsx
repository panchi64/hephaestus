import { createUniqueId, Show } from "solid-js";
import { Portal, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon } from "../primitives/Icon";
import {
  dismissal,
  InDialog,
  useOverlay,
  type DismissProps,
} from "../useOverlay";

export interface DrawerProps extends DismissProps {
  open: boolean;
  /** See `ModalProps.onSubmit`. */
  onSubmit?: () => void;
  title?: string;
  /** Right-aligned header content, shown before the close button. */
  meta?: JSX.Element;
  /** Edge the drawer slides from. Default right. */
  side?: "left" | "right";
  footer?: JSX.Element;
  class?: string;
  children: JSX.Element;
}

/** Side panel over a dim backdrop. Appears instantly, and takes focus as `Modal` does. */
export function Drawer(props: DrawerProps): JSX.Element {
  let panel: HTMLDivElement | undefined;
  const titleId = createUniqueId();
  const dismiss = dismissal(props);
  const overlay = useOverlay({
    open: () => props.open,
    dialog: true,
    root: () => panel,
    onDismiss: dismiss,
    onSubmit: () => props.onSubmit,
  });

  return (
    <Show when={props.open}>
      <Portal>
        <div class="fixed inset-0 z-50 flex bg-bg/80" {...overlay.backdrop}>
          <div
            ref={(el) => {
              panel = el;
            }}
            role="dialog"
            aria-modal="true"
            aria-labelledby={props.title ? titleId : undefined}
            tabindex={-1}
            class={cx(
              "flex h-full w-full max-w-sm flex-col bg-surface shadow-2 outline-none",
              props.side === "left" ? "mr-auto" : "ml-auto",
              props.class,
            )}
          >
            <Show when={props.title}>
              <header class="flex items-center justify-between gap-4 px-4 pt-4 pb-2">
                <Text id={titleId} variant="title" tone="bright">
                  {props.title}
                </Text>
                <div class="flex items-center gap-2">
                  <Show when={props.meta}>{props.meta}</Show>
                  <Show when={props.dismissible !== false}>
                    <button
                      type="button"
                      onClick={dismiss}
                      aria-label="Close"
                      class="text-dim transition-colors hover:text-bright"
                    >
                      <Icon name="close" size={14} />
                    </button>
                  </Show>
                </div>
              </header>
            </Show>
            <div class="scrollbar-thin min-h-0 flex-1 overflow-auto p-4">
              <InDialog value={true}>{props.children}</InDialog>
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
