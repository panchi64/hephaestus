import { createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Select, Tooltip } from "~/ui";
import {
  PERMISSION_LEVELS,
  permissionLevel,
  type PermissionLevel,
} from "../model";

/** Each level's square, warming as the list gives more rope: grey for the level that
 *  only reads, amber for the one that asks at the computer's edge, red for the one where
 *  nothing asks at all. Keyed by the type, so a further level fails to compile until it
 *  is given one. */
const SWATCH: Record<PermissionLevel, string> = {
  plan: "bg-mark",
  auto: "bg-warn",
  full: "bg-alert",
};

/** How far the model may go in this thread. It writes nothing itself: the level goes with
 *  the next send, and the backend stores it and decides what it permits. */
export function PermissionControl(props: {
  level: PermissionLevel;
  onLevelChange: (level: PermissionLevel) => void;
  /** The thread's stored level hasn't arrived, so `level` is the strictest as a stand-in
   *  (`permissionSeat.ts`). Naming it would claim the thread is at Plan. */
  pending?: boolean;
}): JSX.Element {
  const description = createMemo(() =>
    props.pending
      ? "Reading this thread's permission level…"
      : (PERMISSION_LEVELS.find((spec) => spec.id === props.level)
          ?.description ?? ""),
  );

  return (
    // A safety setting, so it never shrinks: every other start cell gives way first.
    <div class="flex shrink-0 items-stretch">
      <Tooltip delay={600} side="top" label={description()}>
        <Select
          // A cell of the composer's status bar; the bar lowercases the label.
          cell
          // No value matches while pending, so the placeholder is what shows.
          value={props.pending ? "" : props.level}
          placeholder="LEVEL…"
          disabled={props.pending}
          onChange={(v) => props.onLevelChange(permissionLevel(v))}
          options={PERMISSION_LEVELS.map((spec) => ({
            value: spec.id,
            label: spec.label,
            short: spec.short,
            description: spec.description,
            swatch: SWATCH[spec.id],
          }))}
          aria-label="Permission level"
        />
      </Tooltip>
    </div>
  );
}
