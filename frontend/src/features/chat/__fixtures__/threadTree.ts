import type { ChatSummary } from "../model";
import type { WorkspaceDirectory } from "../sessionGroups";

const thread = (id: string, over: Partial<ChatSummary> = {}): ChatSummary => ({
  id,
  title: id,
  updatedAt: "2024-03-04T12:00:00Z",
  createdAt: "2024-03-01T12:00:00Z",
  messageCount: 2,
  ...over,
});

/** Children listed ahead of and apart from their parents, a parent that is absent, one
 *  whose project isn't listed, and private threads, one of them under an ordinary one. */
export const threadTree: ChatSummary[] = [
  thread("loose-b"),
  thread("sub-late", { parentId: "loose-a" }),
  thread("loose-a"),
  thread("sub-early", { parentId: "loose-a" }),
  thread("great", { parentId: "grand" }),
  thread("grand", { parentId: "sub-late" }),
  thread("orphan", { parentId: "absent" }),
  thread("filed-sub", { parentId: "filed" }),
  thread("filed", { projectId: "p" }),
  thread("archived", { projectId: "gone" }),
  thread("archived-sub", { parentId: "archived" }),
  thread("secret-stray", { private: true, parentId: "loose-a" }),
  thread("secret-sub", { private: true, parentId: "secret" }),
  thread("secret", { private: true, projectId: "p" }),
];

export const threadTreeDirectories: WorkspaceDirectory[] = [
  { id: "p", label: "acme" },
];
