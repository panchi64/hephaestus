import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState, StatusFlag, Text, type Status } from "~/ui";
import { duration } from "~/lib/format";
import type { HostCommand, HostCommandPhase } from "../model";
import { CommandBoundary, FenceNote } from "./CommandBoundary";
import { createAdoptedOpen } from "./ProcessRow";
import { SurfaceBody, SurfaceCard } from "./surfaceChrome";

/** One stream of output. Capped, so a long log scrolls inside its own row, and broken
 *  anywhere, so an unbroken path or hash can't widen the pane. */
const OUTPUT = "max-h-72 overflow-y-auto whitespace-pre-wrap break-all";

/** The words the transcript's own terminal uses: these are two views of one command. */
const phaseFlag: Record<HostCommandPhase, { status: Status; label: string }> = {
  pending: { status: "warn", label: "Waiting" },
  running: { status: "info", label: "Running" },
  ok: { status: "nominal", label: "OK" },
  error: { status: "alert", label: "Failed" },
  denied: { status: "alert", label: "Denied" },
  stale: { status: "idle", label: "Decided elsewhere" },
};

const iconTone: Record<HostCommandPhase, string> = {
  pending: "text-warn",
  running: "text-info",
  ok: "text-dim",
  error: "text-alert",
  denied: "text-alert",
  stale: "text-dim",
};

/**
 * Every command a thread has run, in one column: what it did to the machine, and what
 * failed. Failed commands rest open and the rest shut, since a failure's output is what
 * the operator came for.
 *
 * Read-only. A command is approved in the dock over the composer, and a second place to
 * answer would disagree with it once either went stale.
 */
export function CommandsSurface(props: {
  commands: () => HostCommand[];
  speaker: string;
}): JSX.Element {
  return (
    <SurfaceBody gap={1}>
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
        <For each={props.commands()}>
          {(command) => <CommandRow command={command} />}
        </For>
      </Show>
    </SurfaceBody>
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
  const flag = () =>
    phaseFlag[c().phase] ?? { status: "idle" as Status, label: c().phase };
  const hasBody = () =>
    Boolean(c().stdout) ||
    Boolean(c().stderr) ||
    c().error != null ||
    c().fenceNote != null ||
    c().reach != null;

  return (
    <SurfaceCard
      open={open()}
      onToggle={toggle}
      icon="terminal"
      iconClass={iconTone[c().phase] ?? "text-dim"}
      label="Command"
      title={c().name}
      detail={c().command}
      gap={1}
      trailing={
        <>
          {/* Said on the closed row: a command the fence did not hold is worth knowing
              about without opening it. */}
          <Show when={c().fenced === false}>
            <StatusFlag status="warn">Unfenced</StatusFlag>
          </Show>
          <Show when={c().elapsedMs !== undefined}>
            <Text variant="micro" tone="dim" class="tabular-nums">
              {duration(c().elapsedMs!)}
            </Text>
          </Show>
          <StatusFlag status={flag().status} dot>
            {flag().label}
          </StatusFlag>
        </>
      }
    >
      <Show
        when={hasBody()}
        fallback={
          <Text variant="micro" tone="dim">
            Nothing to show yet.
          </Text>
        }
      >
        <CommandBoundary command={c()} />
        <Show when={c().stdout}>
          <Text as="div" variant="micro" tone="default" class={OUTPUT}>
            {c().stdout}
          </Text>
        </Show>
        <Show when={c().stderr}>
          <Text as="div" variant="micro" tone="alert" class={OUTPUT}>
            {c().stderr}
          </Text>
        </Show>
        <Show when={c().error}>
          <Text variant="micro" tone="warn" class="break-words">
            {c().error}
          </Text>
        </Show>
        <FenceNote command={c()} />
        <Show when={c().timedOut || c().exitCode != null}>
          <Text variant="micro" tone={c().exitCode === 0 ? "dim" : "alert"}>
            {c().timedOut ? "TIMED OUT" : `EXIT ${c().exitCode}`}
          </Text>
        </Show>
      </Show>
    </SurfaceCard>
  );
}
