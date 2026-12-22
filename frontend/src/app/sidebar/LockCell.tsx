import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Frames,
  Icon,
  RailIconButton,
  StatusCell,
  errorText,
  toast,
} from "~/ui";
import { createInFlight } from "~/lib/inFlight";
import { useSession } from "~/lib/stores/session";

/** LOCK, as the rail footer's trailing cell.
 *
 *  The call is a round trip, so the cell shows a throbber across it, and a failure is
 *  said out loud: "it didn't lock" is the one outcome no calm-looking screen may hide.
 *  It has no keyboard shortcut, on purpose: signing out is never a chord away. */
export function LockCell(props: { variant?: "cell" | "square" }): JSX.Element {
  const session = useSession();
  const locking = createInFlight<"lock">();
  const label = () => (locking.has("lock") ? "Locking…" : "Lock");
  const onLock = (): void => {
    void locking.run("lock", async () => {
      try {
        await session.lock();
      } catch (err) {
        // The screen goes to the gate either way, but the vault's key is the backend's, and
        // it never said it dropped it.
        toast.error(
          `You're signed out here, but the backend never confirmed that the vault is locked. ${errorText(err)}`,
        );
      }
    });
  };
  return (
    <Show
      when={props.variant === "square"}
      fallback={
        <StatusCell
          aria-label={label()}
          disabled={locking.has("lock")}
          onClick={onLock}
          class="border-l border-line px-3"
        >
          <Show
            when={locking.has("lock")}
            fallback={<Icon name="lock" size={16} />}
          >
            <Frames />
          </Show>
          <span class="heph-rail-wide">{label()}</span>
        </StatusCell>
      }
    >
      <RailIconButton
        icon="lock"
        label={label()}
        disabled={locking.has("lock")}
        onClick={onLock}
      />
    </Show>
  );
}
