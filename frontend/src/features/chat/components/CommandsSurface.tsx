import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, cx, EmptyState, StatusFlag, Text } from "~/ui";
import { duration } from "~/lib/format";
import { commandOutcome, tailLines } from "../commandFlag";
import type { HostCommand, HostCommandPhase } from "../model";
import { CommandBoundary, FenceNote } from "./CommandBoundary";
import { createAdoptedOpen } from "./ProcessRow";
import { SurfaceBody, SurfaceCard } from "./surfaceChrome";

/** Lines of output shown before "Show all": the end, where the error usually is. */
const SHOWN_LINES = 12;

const iconTone: Record<HostCommandPhase, string> = {
  pending: "text-warn",
  running: "text-info",
  ok: "text-dim",
  error: "text-alert",
  denied: "text-alert",
  stale: "text-dim",
};

/** Read-only: commands are approved in the composer's dock, and a second place to answer
 *  would disagree with it once either went stale. */
export function CommandsSurface(props: {
  commands: () => HostCommand[];
  speaker: string;
}): JSX.Element {
  return (
    <Show
      when={props.commands().length}
      fallback={
        <EmptyState
          icon="terminal"
          message="No commands yet"
          hint={`What ${props.speaker} runs in this thread lands here.`}
        />
      }
    >
      <SurfaceBody gap={1}>
        <For each={props.commands()}>
          {(command) => <CommandRow command={command} />}
        </For>
      </SurfaceBody>
    </Show>
  );
}

/** One stream of output, never scrolling on its own. Broken anywhere, so an unbroken path
 *  or hash can't widen the pane. */
function Output(props: { text: string; error?: boolean }): JSX.Element {
  const [all, setAll] = createSignal(false);
  const cut = () => tailLines(props.text, SHOWN_LINES);
  return (
    <div class="flex min-w-0 flex-col items-start gap-1">
      <Text
        as="div"
        variant="code"
        class={cx(
          "w-full break-all whitespace-pre-wrap",
          props.error && "border-l-2 border-alert pl-2",
        )}
      >
        {all() ? props.text : cut().tail}
      </Text>
      <Show when={cut().cut}>
        <Button
          variant="ghost"
          size="sm"
          aria-expanded={all() ? "true" : "false"}
          onClick={() => setAll(!all())}
        >
          {all()
            ? "Show less"
            : cut().lines > SHOWN_LINES
              ? `Show all ${cut().lines} lines`
              : "Show all"}
        </Button>
      </Show>
    </div>
  );
}

/** One command: the line it ran, how it ended, and — opened — what it printed. */
function CommandRow(props: { command: HostCommand }): JSX.Element {
  const c = () => props.command;
  const failed = () => c().phase === "error" || c().phase === "denied";
  // A getter, so a command that fails while it is being watched opens too. `undefined`
  // leaves the row to whoever last clicked it.
  const { open, toggle } = createAdoptedOpen({
    get open() {
      return failed() ? true : undefined;
    },
  });
  const outcome = () => commandOutcome(c());
  const hasBody = () =>
    Boolean(c().stdout) ||
    Boolean(c().stderr) ||
    c().error != null ||
    c().fenceNote != null ||
    c().reach != null ||
    c().fenced !== undefined;

  return (
    <SurfaceCard
      open={open()}
      onToggle={toggle}
      icon="terminal"
      iconClass={iconTone[c().phase] ?? "text-dim"}
      title={c().command || c().name}
      headline={
        <Text
          variant="code"
          tone="bright"
          class={
            open()
              ? "block break-all whitespace-pre-wrap"
              : "line-clamp-2 break-all @md:block @md:truncate"
          }
        >
          {c().command || c().name}
        </Text>
      }
      hasBody={hasBody()}
      gap={2}
      meta={
        <>
          {/* On the closed row: a command the fence did not hold is worth knowing about
              without opening it. */}
          <Show when={c().fenced === false}>
            <StatusFlag status="warn">Unfenced</StatusFlag>
          </Show>
          <Show when={c().elapsedMs !== undefined}>
            <Text variant="micro" tone="dim" class="tabular-nums">
              {duration(c().elapsedMs!)}
            </Text>
          </Show>
          <StatusFlag status={outcome().status}>{outcome().label}</StatusFlag>
        </>
      }
    >
      <CommandBoundary command={c()} />
      <Show when={c().stdout}>{(out) => <Output text={out()} />}</Show>
      <Show when={c().stderr}>{(out) => <Output text={out()} error />}</Show>
      <Show when={c().error}>
        <Text variant="caption" tone="warn" class="break-words">
          {c().error}
        </Text>
      </Show>
      <FenceNote command={c()} />
    </SurfaceCard>
  );
}
