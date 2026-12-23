import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  copyToClipboard,
  Icon,
  Menu,
  Row,
  Stack,
  Text,
  Tooltip,
} from "~/ui";
import type { VaultEntry } from "../model";

/** One stored credential. The password is copy-only and never rendered. */
export function CredentialRow(props: {
  entry: VaultEntry;
  onDelete: (entry: VaultEntry) => void;
}): JSX.Element {
  return (
    <div class="flex items-start justify-between gap-3 px-3 py-3">
      <Stack gap={1} class="min-w-0 flex-1">
        <Row gap={2} align="center">
          <Icon name="key" size={12} class="shrink-0 text-mark" />
          <Text variant="label" tone="bright" class="truncate">
            {props.entry.name}
          </Text>
        </Row>
        <Text variant="micro" tone="dim" class="truncate">
          {props.entry.url}
        </Text>
        <Show when={props.entry.username}>
          <Row gap={2} align="center" class="mt-1 min-w-0">
            <Text variant="micro" tone="dim" class="truncate">
              {props.entry.username}
            </Text>
            <Tooltip label="Copy username">
              <button
                type="button"
                aria-label="Copy username"
                class="shrink-0 text-dim transition-colors hover:text-bright"
                onClick={() =>
                  copyToClipboard(props.entry.username, "Username")
                }
              >
                <Icon name="copy" size={10} />
              </button>
            </Tooltip>
          </Row>
        </Show>
      </Stack>
      <Row gap={2} align="center" class="shrink-0">
        <div class="flex items-center gap-2 bg-raised px-2 py-1">
          <Text variant="micro" tone="dim" class="font-mono">
            ••••••••
          </Text>
          <Tooltip label="Copy password">
            <button
              type="button"
              aria-label="Copy password"
              class="text-dim transition-colors hover:text-bright"
              onClick={() => copyToClipboard(props.entry.password, "Password")}
            >
              <Icon name="copy" size={12} />
            </button>
          </Tooltip>
        </div>
        <Menu
          trigger={<Button variant="ghost" size="sm" leading="menu" />}
          items={[
            {
              label: "Delete",
              icon: "trash",
              danger: true,
              onSelect: () => props.onDelete(props.entry),
            },
          ]}
          align="right"
        />
      </Row>
    </div>
  );
}
