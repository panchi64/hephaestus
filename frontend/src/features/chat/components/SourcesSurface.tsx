/** Everything a thread read, filed by how far the run got with each. Rows are not numbered:
 *  the transcript's numbers are per turn, and a second sequence would contradict them. */

import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState } from "~/ui";
import {
  BUCKET_HINT,
  BUCKET_LABEL,
  type SourceInventory,
} from "../viewport/sourceItems";
import { SourceRow } from "./SourceRow";
import { SurfaceBody, SurfaceSection } from "./surfaceChrome";

export function SourcesSurface(props: {
  inventory: () => SourceInventory;
}): JSX.Element {
  const inv = () => props.inventory();
  return (
    <SurfaceBody>
      <Show
        when={inv().items.length}
        fallback={
          <EmptyState
            icon="search"
            message="No sources yet"
            hint="What this thread reads, on the web and in your knowledge base, lands here."
          />
        }
      >
        <For each={inv().groups}>
          {(group) => (
            <SurfaceSection
              label={BUCKET_LABEL[group.bucket]}
              count={group.items.length}
              hint={BUCKET_HINT[group.bucket]}
              gap={1}
              columns
            >
              <For each={group.items}>
                {(item) => <SourceRow item={item} />}
              </For>
            </SurfaceSection>
          )}
        </For>
      </Show>
    </SurfaceBody>
  );
}
