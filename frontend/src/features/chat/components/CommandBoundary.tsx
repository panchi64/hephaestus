import { Show, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Row, Stack, Text } from "~/ui";
import { roomThread, threadToast } from "../whileShown";
import {
  allowableHost,
  boundaryReadout,
  boundaryWords,
} from "../commandBoundary";
import { useAllowHost } from "../allowHostContext";
import { couldnt } from "../couldnt";
import type { CommandBoundaryFacts } from "../model";

/**
 * `reach` is the model's declaration and `fenced` whether an OS fence was applied, so both are
 * shown: a claim must not read as enforcement. The host-reach tool sends no `reach`.
 */
export function CommandBoundary(props: {
  command: CommandBoundaryFacts;
}): JSX.Element {
  const readout = () => boundaryReadout(props.command);
  return (
    <Show when={readout()}>
      {(r) => (
        <Row gap={2} align="baseline" class="flex-wrap">
          <Text variant="micro" tone="dim">
            {boundaryWords(r()).join(" · ")}
            <Show when={r().fence === "unfenced"}>
              <Show when={boundaryWords(r()).length}>{" · "}</Show>
              {/* Warn, not alert: a weaker guarantee, not a failure. */}
              <Text variant="micro" tone="warn">
                Unfenced
              </Text>
            </Show>
          </Text>
          <Show when={r().unfencedReason}>
            <Text variant="caption" tone="dim" class="min-w-0 break-words">
              {r().unfencedReason}
            </Text>
          </Show>
        </Row>
      )}
    </Show>
  );
}

/** A host-reach refusal names no host and gets no button: allowing a domain widens the VM's
 *  egress, which a command on the operator's machine never used. */
export function FenceNote(props: {
  command: CommandBoundaryFacts;
}): JSX.Element {
  return (
    <Show when={props.command.fenceNote}>
      <Stack gap={1} class="min-w-0 items-start">
        <Text variant="caption" tone="warn" class="break-words">
          {props.command.fenceNote}
        </Text>
        <Show when={allowableHost(props.command)}>
          {(host) => <AllowHost host={host()} />}
        </Show>
      </Stack>
    </Show>
  );
}

type AllowState = "idle" | "pending" | "allowed";

function AllowHost(props: { host: string }): JSX.Element {
  const allowHost = useAllowHost();
  const [state, setState] = createSignal<AllowState>("idle");

  async function allow(): Promise<void> {
    if (!allowHost || state() !== "idle") return;
    setState("pending");
    const say = threadToast(roomThread());
    try {
      await allowHost(props.host);
      setState("allowed");
    } catch (err) {
      setState("idle");
      say.error(couldnt(`allow ${props.host}`, err));
    }
  }

  return (
    <Show when={allowHost}>
      <Show
        when={state() !== "allowed"}
        fallback={
          <Text variant="caption" tone="dim" class="break-words">
            {props.host} is allowed for this thread. Retry the command and it
            can reach it.
          </Text>
        }
      >
        {/* A host name can be longer than a narrow pane, so the label wraps. */}
        <Button
          variant="default"
          size="sm"
          leading="link"
          class="h-auto! min-h-6 max-w-full py-1 text-left whitespace-normal!"
          pending={state() === "pending"}
          onClick={() => void allow()}
        >
          <span class="min-w-0 break-all">{`Allow ${props.host} for this thread`}</span>
        </Button>
      </Show>
    </Show>
  );
}
