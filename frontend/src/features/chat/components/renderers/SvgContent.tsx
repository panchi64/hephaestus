/** Renders an SVG artifact as an `<img>` over a re-tagged object URL — an `<img>`
 *  cannot execute embedded script, which is the whole point: SVG bytes are never
 *  `innerHTML`-ed or framed (that would let a model-authored file run as the
 *  operator). Clicking opens the shared Lightbox, matching how inline image
 *  attachments open (`MessageAttachments`). Presentation-only. */

import { createEffect, createMemo, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Lightbox } from "~/ui";
import { createScrollMemory } from "../../scrollMemory";
import type { RendererProps } from "./BlobRead";

export function SvgContent(props: RendererProps): JSX.Element {
  const url = createMemo(() =>
    URL.createObjectURL(new Blob([props.data], { type: "image/svg+xml" })),
  );
  createEffect(url, (u) => () => URL.revokeObjectURL(u));

  const [lightboxOpen, setLightboxOpen] = createSignal(false);
  const scrollRef = createScrollMemory(() => props.scrollKey ?? props.name);

  return (
    <div ref={scrollRef} class="h-full overflow-auto p-3">
      {/* Bare inside the pane's frame (design §8): the image on the region's own
          ground, no card lifted around it. */}
      <button
        type="button"
        onClick={() => setLightboxOpen(true)}
        aria-label={`View ${props.name}`}
        class="flex h-full w-full items-center justify-center"
      >
        <img
          src={url()}
          alt={props.name}
          class="h-full w-full object-contain"
        />
      </button>
      <Lightbox
        items={[{ src: url(), filename: props.name }]}
        index={0}
        open={lightboxOpen()}
        onClose={() => setLightboxOpen(false)}
        onNavigate={() => {}}
      />
    </div>
  );
}
