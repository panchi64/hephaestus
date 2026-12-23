import { For } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Text, type TextTone } from "~/ui";

interface BandCell {
  label: string;
  value: JSX.Element;
  tone?: TextTone;
}

/** A strip of label and value cells split by hairlines (§10.3). Health's alone: its
 *  figures are the page's content, where another page's belong in its header. */
export function InstrumentBand(props: { items: BandCell[] }): JSX.Element {
  return (
    <div class="flex flex-wrap items-stretch divide-x divide-line border border-line bg-surface">
      <For each={props.items}>
        {(cell) => (
          <div class="flex min-w-0 flex-col gap-0.5 px-3 py-2">
            <Text variant="plate" tone="dim">
              {cell.label}
            </Text>
            <Text variant="label" tone={cell.tone ?? "bright"}>
              {cell.value}
            </Text>
          </div>
        )}
      </For>
    </div>
  );
}
