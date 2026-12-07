/** Renders an audio or video artifact via the native `<audio>`/`<video>` element —
 *  no bespoke player chrome, just the browser's own controls. The kind is inferred
 *  from the filename extension (`detectContentKind`); the blob is played from an
 *  object URL, revoked on cleanup/replacement. */

import { createEffect, createMemo, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { detectContentKind } from "../../viewport/viewItems";
import type { RendererProps } from "./BlobRead";

export function MediaPlayer(props: RendererProps): JSX.Element {
  const url = createMemo(() => URL.createObjectURL(props.data));
  createEffect(url, (u) => () => URL.revokeObjectURL(u));

  const kind = createMemo(() => detectContentKind(props.name, null));

  return (
    <div class="flex h-full min-h-0 items-center justify-center p-4">
      <Show
        when={kind() === "video"}
        fallback={<audio class="w-full max-w-md" controls src={url()} />}
      >
        <video
          class="h-full max-h-full w-full max-w-full object-contain"
          controls
          src={url()}
        />
      </Show>
    </div>
  );
}
