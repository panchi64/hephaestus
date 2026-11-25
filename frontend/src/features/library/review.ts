import { api, isApiError } from "~/lib/api";

/** One line of a draft's review. `risky` marks what lets the agent do more unasked. */
export interface ReviewField {
  label: string;
  value: string | string[];
  risky: boolean;
}

/** A draft as the operator reviews it before Publish, which sends `digest` back. */
export interface DraftReview {
  name: string;
  digest: string;
  fields: ReviewField[];
  body: string;
  files: string[];
}

/** Each kind's drafts live under its own route: `skills`, `agents`, `plugins`, `tasks`. */
export type DraftKindPath = "skills" | "agents" | "plugins" | "tasks";

export function fetchDraftReview(
  kind: DraftKindPath,
  name: string,
): Promise<DraftReview> {
  return api.get<DraftReview>(`/${kind}/drafts/${encodeURIComponent(name)}`);
}

/** Publish was refused because the draft changed after it was reviewed. */
export function isStaleDraft(err: unknown): boolean {
  return isApiError(err) && err.status === 409;
}
