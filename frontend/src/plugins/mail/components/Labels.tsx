import { For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Icon, ListRow, Menu, Resource, Text } from "~/ui";
import { refreshMail } from "../data";
import type { EmailLabel, EmailLabels } from "../model";

export interface LabelSectionProps {
  labels: Accessor<EmailLabels>;
  /** The open folder's id, which can be a label's. */
  selectedId: string;
  onSelect: (label: EmailLabel) => void;
  onCreate: () => void;
  onRename: (label: EmailLabel) => void;
  onDelete: (label: EmailLabel) => void;
}

/** The operator's own labels, under the folders. Nothing where the mail service has none. */
export function LabelSection(props: LabelSectionProps): JSX.Element {
  return (
    <Resource
      data={props.labels}
      errorMessage="Couldn't load labels"
      onRetry={refreshMail}
      loading={<></>}
      isEmpty={({ supported }) => !supported}
      empty={<></>}
    >
      {(found) => (
        <div class="mt-1 border-t border-line pt-1">
          <div class="flex h-8 items-center justify-between pr-1 pl-3">
            <Text variant="plate" tone="dim">
              Labels
            </Text>
            <Show when={!found().blocked}>
              <Button
                variant="ghost"
                size="sm"
                leading="plus"
                aria-label="New label"
                title="New label"
                onClick={() => props.onCreate()}
              />
            </Show>
          </div>
          <Show when={found().blocked}>
            <Text variant="caption" tone="dim" as="p" class="px-3 pb-2">
              Reconnect this account to manage its labels.
            </Text>
          </Show>
          <For each={found().labels} keyed={(label) => label.id}>
            {(label) => (
              <div class="relative">
                <ListRow
                  label={label().name}
                  content
                  class="pr-9"
                  selected={label().id === props.selectedId}
                  onClick={() => props.onSelect(label())}
                />
                {/* Beside the row rather than in it, since a button can't hold another. */}
                <div class="absolute inset-y-0 right-1 flex items-center">
                  <Menu
                    trigger={
                      <span class="p-1 text-dim hover:text-bright">
                        <Icon name="more" size={14} />
                        <span class="sr-only">{`Actions for ${label().name}`}</span>
                      </span>
                    }
                    items={[
                      {
                        label: "Rename",
                        icon: "edit",
                        onSelect: () => props.onRename(label()),
                      },
                      {
                        label: "Delete",
                        icon: "trash",
                        danger: true,
                        onSelect: () => props.onDelete(label()),
                      },
                    ]}
                  />
                </div>
              </div>
            )}
          </For>
        </div>
      )}
    </Resource>
  );
}
