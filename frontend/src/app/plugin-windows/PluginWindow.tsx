import {
  createMemo,
  createSignal,
  Errored,
  Loading,
  Match,
  onSettled,
  Show,
  Switch,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import { createSettled } from "~/lib/settled";
import { SandboxedFrame } from "~/features/chat/components/SandboxedFrame";
import { newThread, openThread, openThreadId } from "~/features/chat/data";
import { areaShut } from "~/features/chat/privateArea";
import { openWindowSession } from "~/features/plugins/windows";
import {
  Button,
  ErrorState,
  Icon,
  LoadingText,
  Text,
  cx,
  errorText,
} from "~/ui";
import { connectBridge } from "./bridge/broker";
import {
  windowActions,
  type PluginWindowState,
  type Viewport,
} from "~/lib/stores/pluginWindows";

function viewport(): Viewport {
  return { width: window.innerWidth, height: window.innerHeight };
}

/** Follows a pointer from `pointerdown` until it lets go, reporting each step's travel. */
function drag(
  e: PointerEvent,
  onStep: (dx: number, dy: number) => void,
  onEnd: () => void,
): void {
  e.preventDefault();
  const target = e.currentTarget as HTMLElement;
  target.setPointerCapture(e.pointerId);
  let lastX = e.clientX;
  let lastY = e.clientY;
  const move = (ev: PointerEvent) => {
    onStep(ev.clientX - lastX, ev.clientY - lastY);
    lastX = ev.clientX;
    lastY = ev.clientY;
  };
  // `pointercancel` settles it too: the browser sends that when the gesture is taken away.
  const up = () => {
    target.removeEventListener("pointermove", move);
    target.removeEventListener("pointerup", up);
    target.removeEventListener("pointercancel", up);
    onEnd();
  };
  target.addEventListener("pointermove", move);
  target.addEventListener("pointerup", up);
  target.addEventListener("pointercancel", up);
}

/** One plugin window: a title bar to drag, the plugin's page in a sandboxed frame,
 *  and a corner grip to resize it. */
export function PluginWindow(props: {
  win: PluginWindowState;
  /** Its place in the stack; higher is in front. */
  layer: number;
  top: boolean;
  onSettled: () => void;
}): JSX.Element {
  const [reloadKey, setReloadKey] = createSignal(0);
  // Keyed by window and reload count: moving or resizing the window must not open a
  // new session, which would reload its page.
  const target = createMemo(
    () => ({
      key: `${props.win.key}#${reloadKey()}`,
      pluginId: props.win.pluginId,
      window: props.win.window,
    }),
    { equals: (a, b) => a.key === b.key },
  );
  const session = createMemo(() =>
    openWindowSession(target().pluginId, target().window),
  );
  const opened = createSettled(session);
  // While dragging, the frame would swallow the pointer; a shield over it keeps it here.
  const [dragging, setDragging] = createSignal(false);
  // Set when the page navigated its frame away from the window's own page.
  const [strayed, setStrayed] = createSignal(false);
  let disconnect: (() => void) | undefined;
  let bridgedSrc: string | undefined;
  onSettled(() => () => disconnect?.());

  /** One a private thread's run opened can be named after what was said there, so while the
   *  area is shut it goes by its plugin's name. */
  const title = (): string =>
    props.win.untold && areaShut() ? props.win.plugin : props.win.title;
  const close = (): void => windowActions.close(props.win.key);
  const focus = (): void => windowActions.focus(props.win.key);
  const reload = (): void => {
    setStrayed(false);
    setReloadKey((n) => n + 1);
  };
  const settle = (): void => {
    setDragging(false);
    props.onSettled();
  };

  const onFrameLoad = (frame: HTMLIFrameElement): void => {
    const current = opened.value();
    if (!current) return;
    disconnect?.();
    disconnect = undefined;
    // A session's page loads once. A second load is the page navigating itself, maybe
    // off-site, and the opaque frame can't show where: it gets no port, and the frame goes.
    if (bridgedSrc === current.src) {
      setStrayed(true);
      return;
    }
    bridgedSrc = current.src;
    disconnect = connectBridge(frame, {
      plugin: props.win.plugin,
      window: props.win.window,
      get title() {
        return title();
      },
      bridgeToken: current.bridgeToken,
      permissions: current.permissions,
      close,
      openChat: (prompt) => {
        const open = openThreadId();
        if (prompt)
          newThread({ message: { text: prompt, model: null, unsent: true } });
        else if (open !== null) openThread(open);
        else newThread();
      },
      reopen: reload,
    });
  };

  return (
    <section
      role="dialog"
      aria-label={title()}
      class={cx(
        "pointer-events-auto absolute flex flex-col border bg-surface shadow-2",
        props.top ? "border-line-strong" : "border-line",
      )}
      style={{
        left: `${props.win.x}px`,
        top: `${props.win.y}px`,
        width: `${props.win.width}px`,
        height: `${props.win.height}px`,
        "z-index": props.layer,
      }}
      onPointerDown={focus}
    >
      <header
        class="flex shrink-0 cursor-move select-none items-center justify-between gap-2 border-b border-line px-2 py-1"
        onPointerDown={(e) => {
          if ((e.target as HTMLElement).closest("button")) return;
          setDragging(true);
          drag(
            e,
            (dx, dy) => windowActions.move(props.win.key, dx, dy, viewport()),
            settle,
          );
        }}
      >
        <Text variant="micro" class="truncate">
          {title().toUpperCase()}
        </Text>
        <div class="flex items-center gap-1">
          <button
            type="button"
            aria-label={`Reload ${title()}`}
            class="p-1 text-dim hover:text-text"
            onClick={reload}
          >
            <Icon name="refresh" size={12} />
          </button>
          <button
            type="button"
            aria-label={`Close ${title()}`}
            class="p-1 text-dim hover:text-text"
            onClick={close}
          >
            <Icon name="close" size={12} />
          </button>
        </div>
      </header>
      <div class="relative min-h-0 flex-1">
        <Switch
          fallback={
            <Errored
              fallback={(err, reset) => (
                <ErrorState
                  message="Couldn't open this window"
                  hint={errorText(err())}
                  onRetry={() => {
                    reload();
                    reset();
                  }}
                />
              )}
            >
              <Loading fallback={<LoadingText label="Opening" />}>
                <SandboxedFrame
                  src={session().src}
                  title={title()}
                  policy="plugin"
                  onLoad={onFrameLoad}
                />
              </Loading>
            </Errored>
          }
        >
          <Match when={strayed()}>
            <div class="flex flex-col items-start gap-2 p-3">
              <Text variant="caption" tone="dim">
                This window's page tried to leave the plugin, so it was stopped.
              </Text>
              <Button size="sm" onClick={reload}>
                Reload
              </Button>
            </div>
          </Match>
        </Switch>
        <Show when={dragging()}>
          <div class="absolute inset-0" />
        </Show>
      </div>
      <Show when={props.win.resizable}>
        <div
          aria-hidden="true"
          class="absolute bottom-0 right-0 h-3 w-3 cursor-nwse-resize"
          onPointerDown={(e) => {
            setDragging(true);
            drag(
              e,
              (dw, dh) =>
                windowActions.resize(props.win.key, dw, dh, viewport()),
              settle,
            );
          }}
        />
      </Show>
    </section>
  );
}
