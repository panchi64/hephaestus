import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { ConsoleGroup, Stack, Text } from "~/ui";
import type { RewindRow } from "../rewindRestore";

/** Files about to be put back, as the body of a confirmation dialog: the files in a ruled
 *  group, then what putting back does and does not cover. */
export function RewindRestoreBody(props: {
  rows: RewindRow[];
  /** What this kind of putting back covers. */
  note: string;
  /** The files changed since the last preview, so this one replaces it. */
  changed?: boolean;
}): JSX.Element {
  return (
    <Stack gap={3}>
      <Show when={props.changed}>
        <Text variant="caption" tone="warn">
          Files changed since the last check. This is the current list.
        </Text>
      </Show>
      <ConsoleGroup label="Files" right={<Count n={props.rows.length} />} flush>
        <ul class="max-h-64 divide-y divide-line overflow-y-auto">
          <For each={props.rows}>
            {(row) => (
              <li class="flex flex-col gap-0.5 px-2 py-1">
                <div class="flex items-baseline gap-2">
                  <Text
                    variant="code"
                    tone="bright"
                    class="min-w-0 flex-1 truncate"
                    title={`${row.projectId}/${row.path}`}
                  >
                    {row.path}
                  </Text>
                  <Text variant="meta" tone={row.mark.tone}>
                    {row.mark.label}
                  </Text>
                </div>
                <Show when={row.mark.note}>
                  <Text variant="caption" tone="dim" class="break-words">
                    {row.mark.note}
                  </Text>
                </Show>
              </li>
            )}
          </For>
        </ul>
      </ConsoleGroup>
      <Text variant="caption" tone="dim">
        {props.note}
      </Text>
    </Stack>
  );
}

function Count(props: { n: number }): JSX.Element {
  return (
    <Text variant="meta" tone="dim" class="tabular-nums">
      {props.n}
    </Text>
  );
}
