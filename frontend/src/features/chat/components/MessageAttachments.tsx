import {
  Errored,
  For,
  Loading,
  Show,
  createMemo,
  createSignal,
  isPending,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import { createSettled } from "~/lib/settled";
import {
  AttachmentChip,
  Icon,
  ImageFrame,
  Lightbox,
  LoadingText,
  type LightboxItem,
} from "~/ui";
import { useAuthedBlobUrl } from "~/lib/api";
import { useUploadsSettled } from "~/features/uploads/data";
import type { Upload } from "~/features/uploads/model";
import { attachmentLabel } from "../attachmentLabel";

interface MessageAttachmentsProps {
  /** Upload ids attached to this sent user turn. */
  ids: string[];
}

const isImage = (u: Upload | undefined): boolean =>
  (u?.mime ?? "").startsWith("image/");

/** A single inline image preview at its own aspect. Resolves its preview bytes through the
 *  auth-gated path (an `<img>` can't carry a bearer); clicking opens the shared
 *  Lightbox over the turn's images. Carries the KB-excluded marker so a withheld
 *  image still reads as withheld from the thread (matching the chip it replaced). */
function ImageThumb(props: {
  id: string;
  name: string;
  kbExcluded: boolean;
  onOpen: () => void;
}): JSX.Element {
  const src = useAuthedBlobUrl(() => `/uploads/${props.id}/thumbnail?size=512`);
  const frame = (url: string | undefined, error: boolean) => (
    <ImageFrame
      src={url}
      error={error}
      alt={props.name}
      fit="natural"
      class="max-h-80 max-w-80 min-h-24 min-w-24"
    />
  );
  return (
    <button
      type="button"
      onClick={() => props.onOpen()}
      aria-label={`View ${props.name}`}
      class="relative block cursor-pointer"
    >
      <Errored fallback={frame(undefined, true)}>
        <Loading fallback={frame(undefined, false)}>
          {frame(src(), false)}
        </Loading>
      </Errored>
      <Show when={props.kbExcluded}>
        <span
          class="absolute right-1 top-1 text-warn"
          title="Excluded from knowledge base"
          aria-label="Excluded from knowledge base"
        >
          <Icon name="database" size={12} />
        </span>
      </Show>
    </button>
  );
}

/** Read-only attachments on a sent user turn. Resolves each id against the uploads
 *  seam (the single source of truth — current KB membership, not a stale copy):
 *  image uploads render as inline previews opening a shared Lightbox, everything
 *  else as a chip (`attachmentLabel`). Until the seam resolves nothing is classified,
 *  or every id, images included, would briefly look missing. */
export function MessageAttachments(
  props: MessageAttachmentsProps,
): JSX.Element {
  const uploads = useUploadsSettled();
  // One keyed index rebuilt per list change — O(1) lookups across every item,
  // not a linear scan on every reactive update.
  const byId = createMemo(
    () =>
      new Map<string, Upload>((uploads.value() ?? []).map((u) => [u.id, u])),
  );
  // The shared uploads list hasn't resolved yet (no rows, still loading): hold off
  // classifying so a valid image isn't mistaken for a missing file mid-load.
  const resolving = (): boolean =>
    uploads.value() === undefined && !uploads.failed();

  // Partition by media type: images get inline previews, the rest stay chips.
  const images = createMemo(() =>
    props.ids.filter((id) => isImage(byId().get(id))),
  );
  const others = createMemo(() =>
    props.ids.filter((id) => !isImage(byId().get(id))),
  );

  // Lightbox over this turn's images; null = closed. Only the active item's
  // full-size bytes are fetched (tiles use thumbnails) — re-resolved on navigate.
  const [lightbox, setLightbox] = createSignal<number | null>(null);
  const activeId = () => {
    const i = lightbox();
    return i === null ? undefined : images()[i];
  };
  const activeSrc = useAuthedBlobUrl(() => {
    const id = activeId();
    return id ? `/uploads/${id}/content` : undefined;
  });
  const active = createSettled(activeSrc);
  const activePending = () => isPending(() => activeSrc());
  const items = createMemo<LightboxItem[]>(() =>
    images().map((id, i) => ({
      src: i === lightbox() && !activePending() ? active.value() : undefined,
      error: i === lightbox() && !activePending() ? active.failed() : false,
      filename: byId().get(id)?.name ?? id,
    })),
  );

  return (
    <Show when={props.ids.length > 0}>
      <Show
        when={!resolving()}
        fallback={
          <div class="flex max-w-[80%] justify-end">
            <LoadingText label="Loading attachments" />
          </div>
        }
      >
        <div class="flex max-w-[80%] flex-wrap items-end justify-end gap-2">
          <For each={others()}>
            {(id) => {
              const u = () => byId().get(id);
              const label = () =>
                attachmentLabel(u(), uploads.value() !== undefined);
              return (
                <AttachmentChip
                  name={label().name}
                  status={label().failed ? "error" : undefined}
                  error="The list of uploads didn't load."
                  kbExcluded={u()?.kbExcluded}
                />
              );
            }}
          </For>
          <For each={images()}>
            {(id, i) => (
              <ImageThumb
                id={id}
                name={byId().get(id)?.name ?? id}
                kbExcluded={byId().get(id)?.kbExcluded ?? false}
                onOpen={() => setLightbox(i())}
              />
            )}
          </For>
        </div>
        <Lightbox
          items={items()}
          index={lightbox() ?? 0}
          open={lightbox() !== null}
          onClose={() => setLightbox(null)}
          onNavigate={setLightbox}
        />
      </Show>
    </Show>
  );
}
