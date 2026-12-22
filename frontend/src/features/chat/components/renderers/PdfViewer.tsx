/** Renders a PDF artifact page-by-page via `pdfjs-dist`, fit-width into a canvas.
 *  The document and its worker are loaded lazily (dynamic import) so the ~1MB
 *  pdf.js runtime only ships to conversations that actually view a PDF. */

import { createEffect, createSignal, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import type {
  PDFDocumentProxy,
  RenderTask,
} from "pdfjs-dist/types/src/display/api";
import { Button, ErrorState, Text } from "~/ui";
import { couldnt } from "../../couldnt";
import { BlobRead, type RendererProps } from "./BlobRead";

async function loadPdf(blob: Blob): Promise<PDFDocumentProxy> {
  const pdfjs = await import("pdfjs-dist");
  // Served from a fixed URL (`tooling/paths.ts`); Bun's bundler does not emit a
  // file for `new URL(..., import.meta.url)`.
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
  const buffer = await blob.arrayBuffer();
  return pdfjs.getDocument({ data: buffer }).promise;
}

export function PdfViewer(props: RendererProps): JSX.Element {
  return (
    <BlobRead
      data={props.data}
      read={loadPdf}
      errorMessage="Couldn't load this PDF"
      loadingLabel="Loading view"
    >
      {(doc) => <PdfPages doc={doc()} />}
    </BlobRead>
  );
}

function PdfPages(props: { doc: PDFDocumentProxy }): JSX.Element {
  const [pageNum, setPageNum] = createSignal(1);

  createEffect(
    () => props.doc,
    (doc) => {
      setPageNum(1);
      return () => void doc.loadingTask.destroy();
    },
  );

  let containerEl: HTMLDivElement | undefined;
  let canvasEl: HTMLCanvasElement | undefined;
  let currentRenderTask: RenderTask | undefined;
  const [renderError, setRenderError] = createSignal<string | null>(null);

  const renderPage = async (): Promise<void> => {
    if (!containerEl || !canvasEl) return;
    setRenderError(null);
    try {
      const page = await props.doc.getPage(pageNum());
      const dpr = window.devicePixelRatio || 1;
      const containerWidth = containerEl.clientWidth || 1;
      const unscaled = page.getViewport({ scale: 1 });
      const fitScale = containerWidth / unscaled.width;
      const viewport = page.getViewport({ scale: fitScale * dpr });

      const canvas = canvasEl;
      canvas.width = Math.ceil(viewport.width);
      canvas.height = Math.ceil(viewport.height);
      canvas.style.width = `${containerWidth}px`;
      canvas.style.height = `${viewport.height / dpr}px`;

      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      currentRenderTask?.cancel();
      const task = page.render({ canvas, canvasContext: ctx, viewport });
      currentRenderTask = task;
      await task.promise;
    } catch (err) {
      // A page render cancelled by a fast page flip isn't a real failure.
      if (err instanceof Error && err.name === "RenderingCancelledException") {
        return;
      }
      setRenderError(couldnt("draw this page", err));
    }
  };

  createEffect(
    () => [pageNum(), props.doc],
    () => void renderPage(),
  );

  let resizeObserver: ResizeObserver | undefined;
  const attachContainer = (el: HTMLDivElement): void => {
    containerEl = el;
    resizeObserver = new ResizeObserver(() => void renderPage());
    resizeObserver.observe(el);
  };

  onSettled(() => () => {
    currentRenderTask?.cancel();
    resizeObserver?.disconnect();
  });

  return (
    <div class="flex h-full min-h-0 flex-col">
      <div class="flex shrink-0 items-center justify-center gap-3 px-2 py-1.5">
        <Button
          variant="ghost"
          size="sm"
          disabled={pageNum() <= 1}
          onClick={() => setPageNum((n) => Math.max(1, n - 1))}
        >
          Prev
        </Button>
        <Text variant="micro" tone="dim" class="tabular-nums">
          PAGE {pageNum()}/{props.doc.numPages}
        </Text>
        <Button
          variant="ghost"
          size="sm"
          disabled={pageNum() >= props.doc.numPages}
          onClick={() => setPageNum((n) => Math.min(props.doc.numPages, n + 1))}
        >
          Next
        </Button>
      </div>
      <div ref={attachContainer} class="h-full min-h-0 overflow-auto p-2">
        <Show when={renderError()}>
          {(msg) => <ErrorState message={msg()} />}
        </Show>
        <canvas ref={canvasEl} class="block" />
      </div>
    </div>
  );
}
