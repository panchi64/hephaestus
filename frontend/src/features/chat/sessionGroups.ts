import { compactAge, monthHeading, parseInstant } from "~/lib/format";
import type { ChatSummary } from "./model";

/** The heading for threads the operator has pinned. */
export const PINNED_GROUP = "Pinned";

/** Where a thread lands once it is past the buckets that count in days. */
export const OLDER_GROUP = "Older";

/** A project the operator works in; the caller resolves its label. */
export interface WorkspaceDirectory {
  id: string;
  label: string;
}

interface GroupBase {
  /** Stable identity for keying and for remembering which sections are open. */
  id: string;
  label: string;
  sessions: ChatSummary[];
}

/** A directory's threads. The heading collapses and carries the directory's controls. */
export interface DirectoryGroup extends GroupBase {
  kind: "directory";
  projectId: string;
}

/** Threads from one stretch of time. The heading never collapses: collapse state defaults
 *  to shut, which would hide `Today`. */
export interface RecencyGroup extends GroupBase {
  kind: "recency";
}

export type SessionGroup = DirectoryGroup | RecencyGroup;

export interface GroupingContext {
  directories?: readonly WorkspaceDirectory[];
  /** A pin lifts out only a thread with no project. */
  pinned?: ReadonlySet<string>;
  now?: Date;
}

const NO_PINS: ReadonlySet<string> = new Set();

/**
 * Partitions an already ordered list into the rail's sections: a project's threads under
 * its directory, the rest under Pinned or by recency. Sections appear in the order of
 * their first thread; directories with no threads trail in the order given.
 *
 * A thread whose project isn't among `directories` is left out, because that project is
 * archived. Callers must not render until the directory listing has resolved.
 */
export function groupSessions(
  sessions: ChatSummary[],
  context: GroupingContext = {},
): SessionGroup[] {
  const directories = context.directories ?? [];
  const pinned = context.pinned ?? NO_PINS;
  const now = context.now ?? new Date();
  const named = new Map(directories.map((d) => [d.id, d.label]));
  const groups: SessionGroup[] = [];
  const byId = new Map<string, SessionGroup>();

  const section = (group: SessionGroup): SessionGroup => {
    const existing = byId.get(group.id);
    if (existing) return existing;
    byId.set(group.id, group);
    groups.push(group);
    return group;
  };

  const file = (s: ChatSummary): SessionGroup | undefined => {
    if (s.projectId) {
      const label = named.get(s.projectId);
      return label === undefined
        ? undefined
        : section({
            kind: "directory",
            id: s.projectId,
            label,
            projectId: s.projectId,
            sessions: [],
          });
    }
    const label = pinned.has(s.id)
      ? PINNED_GROUP
      : recencyLabel(s.updatedAt, now);
    return section({ kind: "recency", id: label, label, sessions: [] });
  };

  for (const { session, anchor } of nestUnderParents(sessions))
    file(anchor)?.sessions.push(session);

  for (const d of directories)
    section({
      kind: "directory",
      id: d.id,
      label: d.label,
      projectId: d.id,
      sessions: [],
    });
  return groups;
}

/** The threads the rail has a row for: all but those of a project that isn't listed. A
 *  nested thread goes with the one it hangs from. */
export function withRow(
  sessions: ChatSummary[],
  directories: readonly WorkspaceDirectory[],
): ChatSummary[] {
  const listed = new Set(directories.map((d) => d.id));
  const { ordinary, privateRows } = splitPrivate(sessions);
  const shown = new Set(privateRows);
  for (const { session, anchor } of nestUnderParents(ordinary))
    if (!anchor.projectId || listed.has(anchor.projectId)) shown.add(session);
  return shown.size === sessions.length
    ? sessions
    : sessions.filter((s) => shown.has(s));
}

/** The list split into the Private area's threads and the rest, each keeping its order.
 *  Private threads file only under the area's own section, never by project, pin or
 *  recency, so none of them can surface beside an ordinary thread. */
export function splitPrivate(sessions: ChatSummary[]): {
  ordinary: ChatSummary[];
  privateRows: ChatSummary[];
} {
  const ordinary: ChatSummary[] = [];
  const privateRows: ChatSummary[] = [];
  for (const s of sessions) (s.private ? privateRows : ordinary).push(s);
  return { ordinary, privateRows };
}

/** Moves each thread directly beneath its parent, depth-first. `anchor` is the top-level
 *  thread it hangs from, whose project, pin and recency decide the section. */
function nestUnderParents(
  sessions: ChatSummary[],
): { session: ChatSummary; anchor: ChatSummary }[] {
  const ids = new Set(sessions.map((s) => s.id));
  const children = new Map<string, ChatSummary[]>();
  const top: ChatSummary[] = [];
  for (const s of sessions) {
    if (s.parentId && s.parentId !== s.id && ids.has(s.parentId)) {
      const siblings = children.get(s.parentId);
      if (siblings) siblings.push(s);
      else children.set(s.parentId, [s]);
    } else top.push(s);
  }
  const out: { session: ChatSummary; anchor: ChatSummary }[] = [];
  const seen = new Set<string>();
  const walk = (s: ChatSummary, anchor: ChatSummary) => {
    if (seen.has(s.id)) return;
    seen.add(s.id);
    out.push({ session: s, anchor });
    for (const child of children.get(s.id) ?? []) walk(child, anchor);
  };
  for (const s of top) walk(s, s);
  for (const s of sessions) walk(s, s);
  return out;
}

/** Local midnight `daysBack` days before `d`, from calendar fields: a DST day is not
 *  24 hours long. */
function startOfDay(d: Date, daysBack = 0): number {
  return new Date(
    d.getFullYear(),
    d.getMonth(),
    d.getDate() - daysBack,
  ).getTime();
}

/** Days for the last month, then the month. */
function recencyLabel(updatedAt: string, now: Date): string {
  const t = parseInstant(updatedAt);
  if (Number.isNaN(t)) return OLDER_GROUP;
  if (t >= startOfDay(now)) return "Today";
  if (t >= startOfDay(now, 1)) return "Yesterday";
  if (t >= startOfDay(now, 7)) return "Previous 7 days";
  if (t >= startOfDay(now, 30)) return "Previous 30 days";
  return monthHeading(new Date(t), now);
}

const AGE_LIMIT_MS = 30 * 86_400_000;

/** A rail row's age. Undefined from 30 days on, where the group heading names the month,
 *  and for a stamp that does not parse. */
export function rowAge(
  updatedAt: string,
  now: Date = new Date(),
): string | undefined {
  if (now.getTime() - parseInstant(updatedAt) >= AGE_LIMIT_MS) return undefined;
  return compactAge(updatedAt, now);
}
