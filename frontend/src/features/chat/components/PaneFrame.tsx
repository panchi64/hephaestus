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
 * a header row of its own. The tab already names the view, so the bar does only where no
 * tab can: for a view pinned below, and where the tabs are down to their glyphs.
 */
export function PaneFrame(props: {
  id: SurfaceId;
  named: boolean;
  /** Offers to close the view: the one pinned below. */
  onClose?: () => void;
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
          "flex min-h-9 shrink-0 flex-wrap items-center justify-end gap-1 px-3 py-1",
          !props.named && !props.meta && toolbars() === 0 && "hidden",
        )}
      >
        <Show when={props.named || props.meta}>
          <div class="mr-auto flex min-w-0 items-center gap-2 pr-1">
            <Show when={props.named}>
              <Icon name={spec().icon} class="shrink-0 text-mark" />
              <Text as="h2" variant="plate" tone="default" class="shrink-0">
                {spec().label}
              </Text>
            </Show>
            <Show when={props.meta}>
              {(meta) => (
                <div class="flex min-w-0 items-center">{meta()()}</div>
              )}
            </Show>
          </div>
        </Show>
        {/* No box of its own, so a view's controls grow and wrap across the whole bar. */}
        <div ref={setMount} class="contents" />
        <Show when={props.onClose}>
          {(close) => (
            <Tooltip label="Close" side="bottom">
              <Button
                variant="ghost"
                size="sm"
                leading="close"
                aria-label={`Close ${spec().label}`}
                onClick={() => close()()}
              />
            </Tooltip>
          )}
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
 *  ownership, state) and only their DOM moves. Outside a pane, as in a dialog, they get a
 *  bar of their own in place. */
export function PaneToolbar(props: { children: JSX.Element }): JSX.Element {
  const slot = useContext(PaneToolbarContext);
  onSettled(() => slot?.claim());
  return (
    <Show
      when={slot}
      fallback={
        <div class="@container/pane shrink-0">
          <div class="flex min-h-9 flex-wrap items-center justify-end gap-1 px-3 py-1">
            {props.children}
          </div>
        </div>
      }
    >
      {(pane) => (
        <Show when={pane().mount()}>
          {(el) => <Portal mount={el()}>{props.children}</Portal>}
        </Show>
      )}
    </Show>
  );
}
