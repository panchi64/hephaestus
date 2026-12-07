import { createMemo, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Resource } from "~/ui";

/** What every renderer takes: the artifact's bytes plus the panel's display settings. */
export interface RendererProps {
  data: Blob;
  name: string;
  fontStep?: number;
  softWrap?: boolean;
  scrollKey?: string;
}

export const readBlobText = (blob: Blob): Promise<string> => blob.text();

/** Reads a blob into whatever a renderer displays, with the loading and error arms
 *  every renderer shares. Re-reads when `data` changes, keeping the old view up meanwhile. */
export function BlobRead<T>(props: {
  data: Blob;
  read: (blob: Blob) => Promise<T>;
  errorMessage?: string;
  loadingLabel?: string;
  children: (value: Accessor<T>) => JSX.Element;
}): JSX.Element {
  const value = createMemo(() => props.read(props.data));
  return (
    <Resource
      data={value}
      errorMessage={props.errorMessage ?? "Could not load this file."}
      loadingLabel={props.loadingLabel}
    >
      {props.children}
    </Resource>
  );
}
