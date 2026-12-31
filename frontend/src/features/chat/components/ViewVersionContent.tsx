import {
  createEffect,
  createMemo,
  isPending,
  Match,
  refresh,
  Show,
  Switch,
  type Accessor,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import { api, useAuthedBlobUrl } from "~/lib/api";
import { bytes } from "~/lib/format";
import { createSettled } from "~/lib/settled";
import { Button, CodeBlock, Markdown, Resource, Text } from "~/ui";
import type { ViewPreviewRef } from "../model";
import { detectContentKind, extensionOf } from "../viewport/viewItems";
import { createDownloadSlot, downloadBlob } from "../viewport/downloadRegistry";
import { BlobRead, readBlobText } from "./renderers/BlobRead";
import { CsvTable } from "./renderers/CsvTable";
import { createScrollMemory } from "../scrollMemory";
import { fontStepStyle, frameZoom } from "./renderers/fontStep";
import { JsonTree } from "./renderers/JsonTree";
import { MediaPlayer } from "./renderers/MediaPlayer";
import { PdfViewer } from "./renderers/PdfViewer";
import { RawTextViewer } from "./renderers/RawTextViewer";
import { SandboxedFrame } from "./SandboxedFrame";
import { SvgContent } from "./renderers/SvgContent";

/** At or over this size, text goes to `RawTextViewer`'s virtualized rendering. */
const INLINE_TEXT_THRESHOLD = 200_000;
/** Lower, since markdown renders synchronously on the main thread. */
const INLINE_MARKDOWN_THRESHOLD = 50_000;

/**
 * A version's static preview, routed by content kind, which also arms the panel's download.
 * HTML stays in an opaque-origin sandbox, without `allow-same-origin`, so model-generated
 * markup can't act as the operator.
 */
export function ViewVersionContent(props: {
  preview: ViewPreviewRef;
  title: string;
  /** Manual reload nonce — bumping it reloads the framed HTML preview in place. */
  reloadKey: number;
  /** Zoom step passed through to the renderers that support it. Default 0. */
  fontStep?: number;
  /** Soft-wrap passed through to the renderers that support it. Default false. */
  softWrap?: boolean;
}): JSX.Element {
  const contentPath = (): string =>
    `/views/${props.preview.artifactId}/content`;
  const scrollKey = (): string => `view:${props.preview.artifactId}`;
  const scrollRef = createScrollMemory(scrollKey);

  const kind = createMemo(() =>
    detectContentKind(props.title, props.preview.kind),
  );

  // Image and HTML render through the blob-URL hook: their src can't carry a bearer.
  const isUrlKind = (): boolean => kind() === "image" || kind() === "html";
  const objectUrl = useAuthedBlobUrl(() =>
    isUrlKind() ? contentPath() : undefined,
  );

  // The other kinds, and the download button for every kind, need the raw bytes.
  const blob = createMemo(() => api.getBlob(contentPath()));
  const fetched = createSettled(blob);

  // The settled blob is the previous artifact's while the next one loads or after it
  // fails, so the button stands down rather than offer it under the new title.
  const armDownload = createDownloadSlot("view");
  createEffect(
    () => ({
      b:
        isPending(() => blob()) || fetched.failed()
          ? undefined
          : fetched.value(),
      name: props.title,
    }),
    ({ b, name }) => {
      armDownload(b ? { name, getBlob: async () => b } : null);
    },
  );

  const isTextLike = (): boolean =>
    kind() === "text" || kind() === "code" || kind() === "markdown";

  const codeLang = (): string | undefined =>
    extensionOf(props.title) ?? undefined;

  const fileKind = (): string => {
    const ext = extensionOf(props.title);
    return ext ? `${ext.toUpperCase()} file` : "File";
  };

  const urlArm = (
    render: (url: Accessor<string>) => JSX.Element,
  ): JSX.Element => (
    <Resource
      data={objectUrl}
      loadingLabel="Loading view"
      errorMessage="Couldn't load this version"
    >
      {(url) => <Show when={url()}>{render}</Show>}
    </Resource>
  );

  const blobArm = (render: (b: Accessor<Blob>) => JSX.Element): JSX.Element => (
    <Resource
      data={blob}
      loadingLabel="Loading view"
      errorMessage="Couldn't load this version"
      onRetry={() => void refresh(blob)}
    >
      {render}
    </Resource>
  );

  const inlineText = (b: Accessor<Blob>): JSX.Element => (
    <BlobRead
      data={b()}
      read={readBlobText}
      loadingLabel="Loading view"
      errorMessage="Couldn't load this version"
    >
      {(text) => (
        <Show
          when={kind() !== "code"}
          fallback={
            <CodeBlock
              code={text()}
              lang={codeLang()}
              fontStep={props.fontStep}
              softWrap={props.softWrap}
            />
          }
        >
          <div ref={scrollRef} class="h-full overflow-auto p-3">
            <Show
              when={kind() === "markdown"}
              fallback={
                <Text
                  as="pre"
                  variant="code"
                  class="block whitespace-pre-wrap break-words"
                  style={fontStepStyle(props.fontStep)}
                >
                  {text()}
                </Text>
              }
            >
              <div style={{ zoom: frameZoom(props.fontStep) }}>
                <Markdown dense>{text()}</Markdown>
              </div>
            </Show>
          </div>
        </Show>
      )}
    </BlobRead>
  );

  return (
    <Switch>
      <Match when={kind() === "image"}>
        {urlArm((url) => (
          <img
            src={url()}
            alt={props.title}
            class="h-full w-full object-contain"
          />
        ))}
      </Match>
      <Match when={kind() === "html"}>
        {urlArm((url) => (
          <SandboxedFrame
            src={url()}
            title={props.title}
            reloadKey={props.reloadKey}
            fontStep={props.fontStep}
          />
        ))}
      </Match>
      <Match when={kind() === "svg"}>
        {blobArm((b) => (
          <SvgContent
            data={b()}
            name={props.title}
            fontStep={props.fontStep}
            softWrap={props.softWrap}
            scrollKey={scrollKey()}
          />
        ))}
      </Match>
      <Match when={kind() === "csv"}>
        {blobArm((b) => (
          <CsvTable
            data={b()}
            name={props.title}
            fontStep={props.fontStep}
            softWrap={props.softWrap}
            scrollKey={scrollKey()}
          />
        ))}
      </Match>
      <Match when={kind() === "json"}>
        {blobArm((b) => (
          <JsonTree
            data={b()}
            name={props.title}
            fontStep={props.fontStep}
            softWrap={props.softWrap}
            scrollKey={scrollKey()}
          />
        ))}
      </Match>
      <Match when={kind() === "pdf"}>
        {blobArm((b) => (
          <PdfViewer
            data={b()}
            name={props.title}
            fontStep={props.fontStep}
            softWrap={props.softWrap}
            scrollKey={scrollKey()}
          />
        ))}
      </Match>
      <Match when={kind() === "audio" || kind() === "video"}>
        {blobArm((b) => (
          <MediaPlayer
            data={b()}
            name={props.title}
            fontStep={props.fontStep}
            softWrap={props.softWrap}
            scrollKey={scrollKey()}
          />
        ))}
      </Match>
      <Match when={isTextLike()}>
        {blobArm((b) => (
          <Show
            when={
              b().size <
              (kind() === "markdown"
                ? INLINE_MARKDOWN_THRESHOLD
                : INLINE_TEXT_THRESHOLD)
            }
            fallback={
              <RawTextViewer
                data={b()}
                name={props.title}
                fontStep={props.fontStep}
                softWrap={props.softWrap}
                scrollKey={scrollKey()}
              />
            }
          >
            {inlineText(b)}
          </Show>
        ))}
      </Match>
      <Match when={kind() === "other"}>
        {blobArm((b) => (
          <div class="flex h-full flex-col items-center justify-center gap-2 p-4">
            <Text variant="name" class="max-w-full break-all">
              {props.title}
            </Text>
            <Text variant="micro" tone="dim">
              {fileKind()} · {bytes(b().size)}
            </Text>
            <Button
              variant="ghost"
              size="sm"
              leading="download"
              onClick={() => downloadBlob(props.title, b())}
            >
              Download
            </Button>
          </div>
        ))}
      </Match>
    </Switch>
  );
}
