import { Show, createMemo, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  EmptyState,
  Segmented,
  Select,
  Text,
  type SegmentedOption,
  type SelectOption,
} from "~/ui";
import {
  priorSnapshots,
  type PriorVersion,
  type ViewItem,
} from "../viewport/viewItems";
import { PaneToolbar } from "./PaneFrame";
import { ViewActionRow } from "./ViewActionRow";
import { viewItemTimeLabel } from "./ViewChip";
import { ViewStage } from "./ViewStage";

type Mode = "preview" | "code";

const MODE_OPTIONS: SegmentedOption<Mode>[] = [
  { value: "preview", label: "Preview" },
  { value: "code", label: "Code" },
];

/** The conversation's View, mounted beside the transcript or in the full-screen sheet. It
 *  follows the newest version unless pinned; all view preferences are owned by the caller. */
export function ViewportPanel(props: {
  items: ViewItem[];
  selectedKey: string | null;
  onSelect: (key: string) => void;
  activeTab: Mode;
  onSelectTab: (tab: Mode) => void;
  fontStep: number;
  onFontStep: (step: number) => void;
  softWrap: boolean;
  onToggleWrap: () => void;
  fullscreen: boolean;
  onToggleFullscreen: () => void;
  onKeeper?: (item: ViewItem) => void;
}): JSX.Element {
  // A stale or missing selection falls back to the newest.
  const selected = createMemo<ViewItem | undefined>(() => {
    const items = props.items;
    if (items.length === 0) return undefined;
    return (
      items.find((i) => i.key === props.selectedKey) ?? items[items.length - 1]
    );
  });
  // Bumping reloads only the preview iframe, not the stage around it.
  const [reloadKey, setReloadKey] = createSignal(0);

  const versionOptions = createMemo<SelectOption[]>(() =>
    [...props.items].reverse().map((i) => ({
      value: i.key,
      label: i.label,
      description:
        [viewItemTimeLabel(i), i.keeper && "Keeper"]
          .filter(Boolean)
          .join(" · ") || undefined,
    })),
  );

  const priorVersions = createMemo<PriorVersion[]>(() => {
    const sel = selected();
    return sel ? priorSnapshots(props.items, sel.key) : [];
  });
  const refreshVisible = () =>
    Boolean(selected()) && props.activeTab === "preview";

  // The backend can only bookmark a captured snapshot.
  const keeperEligible = (): boolean => Boolean(selected()?.snapshot);

  return (
    // Not focusable: the focus container is the whole panel (`ChatViewportMounts`).
    <div class="flex h-full min-h-0 flex-col">
      <PaneToolbar>
        <Show when={props.items.length > 0}>
          <Show
            when={props.items.length > 1}
            fallback={
              <Text
                variant="name"
                tone="dim"
                truncate
                class="order-last grow basis-full @sm/pane:order-none @sm/pane:basis-0"
                title={selected()?.label}
              >
                {selected()?.label}
              </Text>
            }
          >
            <Select
              aria-label="Select version"
              size="sm"
              class="order-last min-w-0 grow basis-full @sm/pane:order-none @sm/pane:basis-0"
              options={versionOptions()}
              value={selected()?.key}
              onChange={props.onSelect}
            />
          </Show>
          <Segmented
            aria-label="Preview or code"
            fill={false}
            options={MODE_OPTIONS}
            value={props.activeTab}
            onChange={props.onSelectTab}
          />
        </Show>
        {/* Full screen is left from here, so the actions outlive an emptied list. */}
        <Show when={props.items.length > 0 || props.fullscreen}>
          <ViewActionRow
            keeper={selected()?.keeper}
            onKeeper={
              props.onKeeper && keeperEligible()
                ? () => props.onKeeper!(selected()!)
                : undefined
            }
            fontStep={props.fontStep}
            onFontStep={props.onFontStep}
            softWrap={props.softWrap}
            onToggleWrap={props.onToggleWrap}
            onRefresh={
              refreshVisible() ? () => setReloadKey((k) => k + 1) : undefined
            }
            fullscreen={props.fullscreen}
            onToggleFullscreen={props.onToggleFullscreen}
          />
        </Show>
      </PaneToolbar>
      <Show
        when={props.items.length > 0}
        fallback={
          <EmptyState
            icon="artifact"
            message="Nothing to show yet"
            hint="Pages, charts, files, and live servers from this thread appear here."
          />
        }
      >
        <div class="min-h-0 flex-1">
          {/* Stays mounted across versions so the live iframe survives a relabel. */}
          <Show when={selected()}>
            {(entry) => (
              <ViewStage
                entry={entry()}
                mode={props.activeTab}
                reloadKey={reloadKey()}
                priorVersions={priorVersions()}
                fontStep={props.fontStep}
                softWrap={props.softWrap}
              />
            )}
          </Show>
        </div>
      </Show>
    </div>
  );
}
