import { Show, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Row, Stack, Text } from "~/ui";
import { roomThread, threadToast } from "../whileShown";
import { allowableHost, boundaryReadout } from "../commandBoundary";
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
        <Row gap={2} align="center" class="flex-wrap">
          {/* `meta` rather than `plate`: this reports a state, it doesn't name a region. */}
          <Show when={r().reach}>
            <Text variant="meta" tone="dim">
              Reach {r().reach}
            </Text>
          </Show>
          <Show when={r().ranWithNetwork}>
            <Text variant="meta" tone="dim">
              Ran with network
            </Text>
          </Show>
          <Show when={r().fence === "fenced"}>
            <Text variant="meta" tone="dim">
              Fenced
            </Text>
          </Show>
          <Show when={r().fence === "unfenced"}>
            {/* Warn, not alert: an unfenced command is a weaker guarantee, not a failure. */}
            <Text variant="meta" tone="warn">
              Unfenced
            </Text>
            <Show when={r().unfencedReason}>
              <Text variant="caption" tone="dim" class="min-w-0 break-words">
                {r().unfencedReason}
              </Text>
            </Show>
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
      <Stack gap={1} class="items-start">
        <Text variant="micro" tone="warn" class="break-words">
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
        <Button
          variant="default"
          size="sm"
          leading="link"
          pending={state() === "pending"}
          onClick={() => void allow()}
        >
          {`Allow ${props.host} for this thread`}
        </Button>
      </Show>
    </Show>
  );
}
