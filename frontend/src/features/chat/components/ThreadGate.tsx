import { Match, Switch } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, EmptyState, LoadingText, toast } from "~/ui";
import { ensureUnlocked } from "~/features/private";
import { couldnt } from "../couldnt";
import { newThread } from "../threadNavigation";
import { useThreadView } from "../useThreadRoute";

/** Shows the room for a thread it can show, and otherwise says why not. The room stays
 *  mounted from one thread to the next. */
export function ThreadGate(props: { children: JSX.Element }): JSX.Element {
  const view = useThreadView();
  const unlock = () =>
    void ensureUnlocked().catch((err: unknown) =>
      toast.error(couldnt("open private threads", err)),
    );
  return (
    <Switch fallback={props.children}>
      <Match when={view().kind === "entry"}>
        <Centered>
          <LoadingText label="Loading" />
        </Centered>
      </Match>
      <Match when={view().kind === "locked"}>
        <Centered>
          <EmptyState
            icon="lock"
            message="Private thread"
            hint="Enter your PIN to open it."
            action={
              <Button variant="primary" onClick={unlock}>
                Unlock
              </Button>
            }
          />
        </Centered>
      </Match>
      <Match when={view().kind === "missing"}>
        <Centered>
          <EmptyState
            icon="chat"
            message="Thread not found"
            hint="It may have been deleted, or the link may be wrong."
            action={
              <Button variant="primary" onClick={() => newThread()}>
                New thread
              </Button>
            }
          />
        </Centered>
      </Match>
    </Switch>
  );
}

function Centered(props: { children: JSX.Element }): JSX.Element {
  return (
    <div class="flex h-full items-center justify-center">{props.children}</div>
  );
}
