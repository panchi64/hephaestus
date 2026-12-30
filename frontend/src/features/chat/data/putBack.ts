import { api } from "~/lib/api";

export interface TurnFile {
  path: string;
  status: "added" | "modified" | "deleted";
}

/** What one turn changed in a project folder, by any means. */
export interface TurnProjectChanges {
  projectId: string;
  name: string;
  files: TurnFile[];
}

export interface TurnChanges {
  projects: TurnProjectChanges[];
  /** Added folders the thread may write, whose changes are never kept. */
  notCovered: string[];
}

export interface PutBackResult {
  reverted: number;
  /** Left as they are because they changed again since the turn. */
  skipped: { projectId: string; path: string; reason: string }[];
}

const url = (conversationId: string) =>
  `/conversations/${conversationId}/turns/put-back`;

export async function fetchTurnChanges(
  conversationId: string,
  messageId: string,
): Promise<TurnChanges> {
  return api.get<TurnChanges>(
    `${url(conversationId)}?messageId=${encodeURIComponent(messageId)}`,
  );
}

export async function putBackTurn(
  conversationId: string,
  messageId: string,
): Promise<PutBackResult> {
  return api.post<PutBackResult>(url(conversationId), { messageId });
}
