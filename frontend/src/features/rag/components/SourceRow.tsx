import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Icon,
  ListRow,
  Menu,
  StatusFlag,
  Text,
  Tooltip,
  type MenuItem,
} from "~/ui";
import { useSettingsRoute } from "~/app/settings-dialog/useSettingsRoute";
import { openableSection } from "~/features/health/remediation";
import { plural, relativeTime } from "~/lib/format";
import { INDEX_STATUS, type RagSource } from "../model";

/** One source. Its controls sit beside the row, so a clickable row never nests a button. */
export function SourceRow(props: {
  source: RagSource;
  reindexing: boolean;
  onReindex: (source: RagSource) => void;
  onRemove: (source: RagSource) => void;
}): JSX.Element {
  const settings = useSettingsRoute();

  const folderMenuItems = (): MenuItem[] => [
    {
      label: "Reindex",
      icon: "refresh",
      pending: props.reindexing,
      hint: "Already reindexing. This can take a few minutes.",
      onSelect: () => props.onReindex(props.source),
    },
    {
      label: "Remove",
      icon: "trash",
      danger: true,
      onSelect: () => props.onRemove(props.source),
    },
  ];
  const openSettings = () => {
    const section = props.source.settingsSection;
    return section ? () => settings.show(openableSection(section)) : undefined;
  };

  return (
    <div class="flex items-center gap-2 pr-3">
      <ListRow
        class="min-w-0 flex-1"
        label={props.source.label}
        leading={props.source.icon}
        href={props.source.href ?? undefined}
        onClick={openSettings()}
        right={
          <span class="flex items-center gap-3 shrink-0">
            <Text variant="micro" tone="dim">
              {plural(props.source.docCount, "item")}
            </Text>
            <Show when={props.source.lastIndexedAt}>
              {(at) => (
                <Text variant="micro" tone="dim" class="hidden sm:inline">
                  {relativeTime(at())}
                </Text>
              )}
            </Show>
            <Show when={props.source.status !== "indexed"}>
              <StatusFlag status={INDEX_STATUS[props.source.status].flag}>
                {INDEX_STATUS[props.source.status].label}
              </StatusFlag>
            </Show>
          </span>
        }
      />
      <Show
        when={props.source.kind === "folder"}
        fallback={
          <Show when={props.source.reindexable}>
            <Tooltip label="Reindex" side="top">
              <Button
                variant="ghost"
                size="sm"
                leading="refresh"
                aria-label={`Reindex ${props.source.label}`}
                pending={props.reindexing}
                onClick={() => props.onReindex(props.source)}
              />
            </Tooltip>
          </Show>
        }
      >
        <Menu
          trigger={
            <span class="px-1 text-dim hover:text-bright">
              <Icon name="more" size={14} />
            </span>
          }
          items={folderMenuItems()}
        />
      </Show>
    </div>
  );
}
