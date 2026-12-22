import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Icon, StatusFlag, Text, cx, type IconName } from "~/ui";
import { parseInstant } from "~/lib/format";
import { detectContentKind, type ViewItem } from "../viewport/viewItems";

/** Fallback for callers that have only an icon, not a `ViewItem`. */
const ICON_WORD: Partial<Record<IconName, string>> = {
  play: "Live",
  image: "Image",
  artifact: "Snapshot",
  file: "File",
};

/** A live overlay reads "Live" even though it sits on a snapshot. */
export function classifyViewItem(item: ViewItem): {
  icon: IconName;
  word: string;
} {
  if (item.live) return { icon: "play", word: "Live" };
  const kind = detectContentKind(null, item.snapshot?.preview?.kind ?? null);
  if (kind === "image") return { icon: "image", word: "Image" };
  return { icon: "artifact", word: "Snapshot" };
}

/** Parses the `V{n}` that `collectViewItems` puts at the head of `item.label`. */
export function viewItemVersionLabel(item: ViewItem): string | undefined {
  const m = /^V(\d+)/.exec(item.label);
  return m ? `V${m[1]}` : undefined;
}

/** Operator-local `HH:MM`; absent for a standalone live head. */
export function viewItemTimeLabel(item: ViewItem): string | undefined {
  const iso = item.snapshot?.createdAt;
  if (!iso) return undefined;
  const d = new Date(parseInstant(iso));
  if (Number.isNaN(d.getTime())) return undefined;
  const p = (n: number) => n.toString().padStart(2, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** A transcript marker that opens a View item in the viewport. */
export function ViewChip(props: {
  icon: IconName;
  label: string;
  live?: boolean;
  onOpen: () => void;
  /** Defaults to a word derived from `icon`. */
  kindWord?: string;
  /** A version label or an HH:MM time. */
  meta?: string;
  /** An unseen item. Shown by brightness and a tag, never a color. */
  isNew?: boolean;
}): JSX.Element {
  const kindWord = () => props.kindWord ?? ICON_WORD[props.icon] ?? "View";
  return (
    <button
      type="button"
      onClick={() => props.onOpen()}
      class={cx(
        // No fill or shadow at rest (design §6: nothing in the flow floats).
        "group/chip flex w-full items-center gap-2",
        // A 24px row, matching the process rows around it.
        "px-2 py-1 text-left transition-colors hover:bg-raised",
        props.isNew && "opacity-80",
      )}
    >
      <Icon
        name={props.icon}
        size={12}
        class="shrink-0 text-dim transition-colors group-hover/chip:text-text"
      />
      <Text variant="meta" tone="default">
        {kindWord()}
      </Text>
      <Text variant="micro" tone="dim" class="min-w-0 flex-1 truncate">
        {props.label}
      </Text>
      <Show when={props.meta}>
        <Text variant="micro" tone="dim">
          {props.meta}
        </Text>
      </Show>
      <Show when={props.isNew}>
        <Text variant="micro" tone="dim" class="tracking-label">
          New
        </Text>
      </Show>
      <Show when={props.live}>
        <StatusFlag status="live" dot pulse>
          Live
        </StatusFlag>
      </Show>
      <Icon
        name="chevron-right"
        size={12}
        class="shrink-0 text-dim transition-colors group-hover/chip:text-bright"
      />
    </button>
  );
}
