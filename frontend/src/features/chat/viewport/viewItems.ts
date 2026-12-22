/** Derives the View's version list from the transcript blocks and snapshots. A live server
 *  overlays the latest snapshot: its preview is the server, its code that snapshot's files. */

import type { IconName } from "~/ui";
import type {
  ChatMessage,
  SnapshotFile,
  ViewLiveRef,
  ViewPreviewRef,
  ViewSnapshotRef,
} from "../model";

/** One View version: a snapshot, optionally overlaid by the live head, or a lone live head. */
export interface ViewItem {
  key: string;
  label: string;
  /** The viewport follows this one when nothing is pinned. */
  isLatest: boolean;
  snapshot?: ViewSnapshotRef;
  live?: ViewLiveRef;
  /** Unset until a consumer populates it. */
  kind?: ViewContentKind;
  /** Pinned as a keeper (backend-owned). */
  keeper?: boolean;
}

/** Picks the renderer in `chat/components/renderers/`. */
export type ViewContentKind =
  | "html"
  | "image"
  | "text"
  | "markdown"
  | "csv"
  | "json"
  | "svg"
  | "pdf"
  | "audio"
  | "video"
  | "code"
  | "other";

const AUDIO_EXTENSIONS = new Set(["mp3", "wav", "ogg", "m4a", "flac"]);
const VIDEO_EXTENSIONS = new Set(["mp4", "webm", "mov"]);
const CODE_EXTENSIONS = new Set([
  "ts",
  "tsx",
  "js",
  "jsx",
  "py",
  "rs",
  "go",
  "css",
  "sh",
  "yml",
  "yaml",
  "toml",
  "sql",
]);
// `.jsonl` is here because JsonTree parses a single JSON document.
const TEXT_EXTENSIONS = new Set(["txt", "log", "jsonl"]);

/** Lowercased, without the dot; null for dotfiles like `.env` and names ending in a dot. */
export function extensionOf(filename: string | null): string | null {
  if (!filename) return null;
  const dot = filename.lastIndexOf(".");
  if (dot <= 0 || dot === filename.length - 1) return null;
  return filename.slice(dot + 1).toLowerCase();
}

/** `.svg` beats an `image` previewKind so it renders as SVG rather than a raster `<img>`. */
export function detectContentKind(
  filename: string | null,
  previewKind: string | null,
): ViewContentKind {
  if (previewKind === "html") return "html";
  const ext = extensionOf(filename);
  if (ext === "svg") return "svg";
  if (previewKind === "image") return "image";
  if (ext === "csv") return "csv";
  if (ext === "json") return "json";
  if (ext === "md" || previewKind === "markdown") return "markdown";
  if (ext === "pdf") return "pdf";
  if (ext && AUDIO_EXTENSIONS.has(ext)) return "audio";
  if (ext && VIDEO_EXTENSIONS.has(ext)) return "video";
  if (ext && CODE_EXTENSIONS.has(ext)) return "code";
  if ((ext && TEXT_EXTENSIONS.has(ext)) || previewKind === "text")
    return "text";
  return "other";
}

/** Selection key for a standalone live head. */
export const LIVE_KEY = "live";
export const snapshotKey = (snapshotId: string): string =>
  `snapshot-${snapshotId}`;
/** A null kind means a live/auto preview. */
export function versionIcon(
  kind: ViewPreviewRef["kind"] | null | undefined,
): IconName {
  return kind === "image" ? "image" : kind === "html" ? "artifact" : "file";
}

function isHtmlPath(path: string): boolean {
  return /\.html?$/i.test(path);
}

/** `index.html` if present, else the first HTML file. */
export function pickEntryHtml(files: SnapshotFile[]): string | undefined {
  const html = files.filter((f) => isHtmlPath(f.path));
  if (html.length === 0) return undefined;
  const index = html.find((f) => /(^|\/)index\.html?$/i.test(f.path));
  return (index ?? html[0]).path;
}

function entryLabel(item: ViewItem, n: number, isLatest: boolean): string {
  const title = (item.snapshot?.title ?? "").trim();
  const parts = [`V${n}`];
  if (title) parts.push(title);
  const isLive = Boolean(item.live);
  if (isLatest) parts.push(isLive ? "live" : "latest");
  return parts.join(" · ");
}

/** Snapshots in mint order, the last being latest; message blocks supply only the live head. */
export function collectViewItems(
  messages: ChatMessage[],
  snapshots: ViewSnapshotRef[] = [],
): ViewItem[] {
  let live: ViewLiveRef | null = null;
  for (const m of messages)
    for (const b of m.blocks ?? []) if (b.kind === "view_live") live = b.live;

  const items: ViewItem[] = snapshots.map((s) => ({
    key: snapshotKey(s.snapshotId),
    label: "",
    isLatest: false,
    snapshot: s,
  }));

  if (live) {
    const lastSnap = [...items].reverse().find((i) => i.snapshot);
    if (lastSnap) lastSnap.live = live;
    else items.push({ key: LIVE_KEY, label: "", isLatest: false, live });
  }

  if (items.length === 0) return items;
  items[items.length - 1].isLatest = true;

  items.forEach((item, i) => {
    item.label = entryLabel(item, i + 1, item.isLatest);
    item.keeper = item.snapshot?.keeper ?? false;
  });
  return items;
}

export interface PriorVersion {
  id: string;
  label: string;
}

/** Snapshots before `key`, oldest first: what its code view can diff against. */
export function priorSnapshots(items: ViewItem[], key: string): PriorVersion[] {
  const out: PriorVersion[] = [];
  for (const item of items) {
    if (item.key === key) break;
    if (item.snapshot)
      out.push({ id: item.snapshot.snapshotId, label: item.label });
  }
  return out;
}

// Module-level so claims survive the screen remounting on navigation.
const autoOpened = new Set<string>();

/** True once per key, so a manual close is respected. */
export function claimAutoOpen(conversationId: string): boolean {
  if (autoOpened.has(conversationId)) return false;
  autoOpened.add(conversationId);
  return true;
}
