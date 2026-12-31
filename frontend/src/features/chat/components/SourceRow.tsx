import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Chip, Text } from "~/ui";
import { hostLabel, relativeTime } from "~/lib/format";
import { isRawId, originName, passageName } from "../sources";
import type { SourceItem } from "../viewport/sourceItems";
import { Sep, createAdoptedOpen } from "./ProcessRow";
import { SurfaceCard } from "./surfaceChrome";

/** A passage's locator, unless it is only an id. */
const locator = (item: SourceItem): string | undefined =>
  item.ref && !isRawId(item.ref) ? item.ref : undefined;

/** One source: what it is, where it came from and, opened, the passage the run saw. */
export function SourceRow(props: { item: SourceItem }): JSX.Element {
  const s = () => props.item;
  const { open, toggle } = createAdoptedOpen({});
  const passage = () => s().kind === "corpus";
  const hasBody = () =>
    Boolean(s().snippet) || Boolean(s().url) || Boolean(s().ref);
  // A page without a title goes by its host: a column of full urls can't be scanned.
  const name = () => {
    if (passage()) return passageName(s().title, s().origin);
    return s().title || (s().url ? hostLabel(s().url!) : "Untitled");
  };
  /** The site or the document, where it says more than the name does. */
  const place = (): string | undefined => {
    const where = passage()
      ? (locator(s()) ?? originName(s().origin))
      : s().url && hostLabel(s().url!);
    return where && where !== name() ? where : undefined;
  };
  // Narrower than the chip's scheme list: a `mailto:` source is not a page to open.
  const page = () => (/^https?:/i.test(s().url ?? "") ? s().url! : undefined);

  return (
    <SurfaceCard
      open={open()}
      onToggle={toggle}
      icon={passage() ? "library" : "link"}
      title={name()}
      headline={
        <span class="flex min-w-0 flex-col">
          <span class="sr-only">{passage() ? "Passage: " : "Page: "}</span>
          <Text variant="name" tone="bright" class="line-clamp-2 break-words">
            {name()}
          </Text>
          <Show when={place()}>
            <Text variant="micro" tone="dim" truncate>
              {place()}
            </Text>
          </Show>
        </span>
      }
      hasBody={hasBody()}
      meta={
        s().sightings > 1 ? (
          <Text variant="micro" tone="dim" class="tabular-nums">
            ×{s().sightings}
          </Text>
        ) : undefined
      }
      aside={
        <Show when={page()}>
          {(url) => (
            <span class="shrink-0 py-0.5 pr-1">
              <Button
                variant="ghost"
                size="sm"
                href={url()}
                external
                title={url()}
                aria-label={`Open ${name()} in a new tab`}
              >
                Open
              </Button>
            </span>
          )}
        </Show>
      }
    >
      <SourceDates item={s()} />
      <Show when={s().snippet}>
        <Text as="p" variant="body" tone="default" class="break-words">
          {s().snippet}
        </Text>
      </Show>
      <SourceAddress item={s()} />
    </SurfaceCard>
  );
}

/** `published` is the provider's own string, never parsed, so it prints verbatim.
 *  `retrievedAt` is the backend's ISO stamp, which is safe to make relative. */
function SourceDates(props: { item: SourceItem }): JSX.Element {
  const s = () => props.item;
  return (
    <Show when={s().published || s().retrievedAt}>
      <div class="flex flex-wrap items-baseline gap-x-2">
        <Show when={s().published}>
          <Text variant="micro" tone="dim">
            published {s().published}
          </Text>
        </Show>
        <Show when={s().published && s().retrievedAt}>
          <Sep />
        </Show>
        <Show when={s().retrievedAt}>
          <Text variant="micro" tone="dim">
            read {relativeTime(s().retrievedAt!)}
          </Text>
        </Show>
      </div>
    </Show>
  );
}

/** A page gets a chip that opens it; a passage's locator is static, having no tab to open. */
function SourceAddress(props: { item: SourceItem }): JSX.Element {
  const s = () => props.item;
  return (
    <div class="flex flex-wrap items-center gap-2">
      <Show
        when={s().url}
        fallback={
          <Show when={locator(s())}>
            <Chip leading="library" class="max-w-full break-all">
              {locator(s())}
            </Chip>
          </Show>
        }
      >
        <Chip leading="link" href={s().url!} title={s().url!}>
          {hostLabel(s().url!)}
        </Chip>
      </Show>
      <Show when={s().kind === "corpus"}>
        <Text variant="micro" tone="dim" class="min-w-0 truncate">
          {originName(s().origin)}
        </Text>
      </Show>
    </div>
  );
}
