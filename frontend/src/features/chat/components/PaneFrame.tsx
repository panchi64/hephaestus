import {
  createContext,
  createSignal,
  Loading,
  onSettled,
  Show,
  useContext,
  type Accessor,
} from "solid-js";
import { Portal, type JSX } from "@solidjs/web";
import { Button, cx, Icon, LoadingText, Text, Tooltip } from "~/ui";
import { surfaceSpec, type SurfaceId } from "../viewport/surfaces";

/**
 * What every view in the side panel wears: one bar with its figures and its own controls,
 * and the loading boundary its reads stop at. The bar is drawn here so a view never draws
 * a heading of its own; the tab already names it, and a view pinned below, which has no
 * tab over it, gets its name and a close.
 */
export function PaneFrame(props: {
  id: SurfaceId;
  /** Name the view and offer to close it: it is the one pinned below. */
  named: boolean;
  onClose: () => void;
  meta?: () => JSX.Element;
  children: JSX.Element;
}): JSX.Element {
  const spec = () => surfaceSpec(props.id);
  const [mount, setMount] = createSignal<HTMLElement>();
  const [toolbars, setToolbars] = createSignal(0);
  const slot: ToolbarSlot = {
    mount,
    claim: () => {
      setToolbars((n) => n + 1);
      return () => setToolbars((n) => n - 1);
    },
  };
  return (
    // Two containers: the bar's controls size against the pane by name, and a view's own
    // layout queries the unnamed one, since a pane's width is the operator's drag.
    <div class="@container/pane flex min-h-0 min-w-0 flex-1 flex-col">
      <div
        class={cx(
          "flex min-h-9 shrink-0 items-center gap-2 px-3 py-1",
          !props.named && !props.meta && toolbars() === 0 && "hidden",
        )}
      >
        <Show when={props.named}>
          <Icon name={spec().icon} class="shrink-0 text-mark" />
          <Text variant="plate" tone="default" class="min-w-0 truncate">
            {spec().label}
          </Text>
        </Show>
        <Show when={props.meta}>
          {(meta) => <div class="flex min-w-0 items-center">{meta()()}</div>}
        </Show>
        <div
          ref={setMount}
          class="ml-auto flex min-w-0 items-center justify-end gap-1"
        />
        <Show when={props.named}>
          <Tooltip label="Close" side="bottom">
            <Button
              variant="ghost"
              size="sm"
              leading="close"
              aria-label={`Close ${spec().label}`}
              onClick={() => props.onClose()}
            />
          </Tooltip>
        </Show>
      </div>
      {/* The boundary is here so a pending read blanks this pane and not the room. */}
      <div class="@container flex min-h-0 min-w-0 flex-1 flex-col">
        <PaneToolbarContext value={slot}>
          <Loading fallback={<LoadingText class="px-3 py-2" />}>
            {props.children}
          </Loading>
        </PaneToolbarContext>
      </div>
    </div>
  );
}

interface ToolbarSlot {
  mount: Accessor<HTMLElement | undefined>;
  /** Say the bar has something in it; returns the release. */
  claim: () => () => void;
}

const PaneToolbarContext = createContext<ToolbarSlot | null>(null);

/** A view's own controls, drawn in its pane's bar. They stay in the view's tree (context,
 *  ownership, state) and only their DOM moves. Outside a pane they render in place. */
export function PaneToolbar(props: { children: JSX.Element }): JSX.Element {
  const slot = useContext(PaneToolbarContext);
  onSettled(() => slot?.claim());
  return (
    <Show when={slot} fallback={props.children}>
      {(pane) => (
        <Show when={pane().mount()}>
          {(el) => <Portal mount={el()}>{props.children}</Portal>}
        </Show>
      )}
    </Show>
  );
}
