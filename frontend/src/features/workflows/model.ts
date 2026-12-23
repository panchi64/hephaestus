/** A workflow is a prompt run only when the operator types its name; the model never learns it
 *  exists. So unlike publishing a skill, `enabled` is no trust boundary. */

/** There is no summary/detail split: the list ships whole workflows and the editor opens
 *  what it already has. */
export interface Workflow {
  id: string;
  /** What the operator types after the slash. Also the uniqueness key. */
  name: string;
  /** The picker's row label. Falls back to the name, server-side, so it is never blank. */
  title: string;
  /** The line under it in the picker. */
  description: string;
  /** The template — the only field here a model ever reads. */
  body: string;
  /** What to type after the name ("the version"), or null when it takes nothing. */
  argumentHint: string | null;
  /** Whether the picker offers it. Not a trust boundary — see the module note. */
  enabled: boolean;
  createdAt: string;
  updatedAt: string;
}

/* Display-only mirrors of the backend's rules: the backend decides and its 422 message
   renders. Never gate a submit on these. */

export const WORKFLOW_NAME_MAX = 64;
export const WORKFLOW_TITLE_MAX = 120;
export const WORKFLOW_DESCRIPTION_MAX = 400;
export const WORKFLOW_ARGUMENT_HINT_MAX = 120;
export const WORKFLOW_BODY_MAX = 8000;

/** Lowercase letters, numbers, hyphens and underscores — the same shape a sub-agent's
 *  name has, because both are typed after the same slash. */
export const WORKFLOW_NAME_PATTERN = /^[a-z0-9]([a-z0-9_-]*[a-z0-9])?$/;

/** What the backend will store: it normalises `Stand Up` or a leading slash rather than
 *  refusing, so validate this, not the raw text, or the field goes red on a name that saves. */
export function normalizeWorkflowName(raw: string): string {
  return raw.trim().replace(/^\/+/, "").toLowerCase().replaceAll(" ", "-");
}

/** `"12 / 64"` — the live count under a length-limited field. */
export function charCount(value: string, max: number): string {
  return `${value.length} / ${max}`;
}

/** The fields the editor's Save writes. */
export interface WorkflowDraft {
  name: string;
  title: string;
  description: string;
  argumentHint: string;
  body: string;
}

export function draftOf(workflow: Workflow): WorkflowDraft {
  return {
    name: workflow.name,
    title: workflow.title,
    description: workflow.description,
    argumentHint: workflow.argumentHint ?? "",
    body: workflow.body,
  };
}

// Each field is read by name so a store draft stays tracked inside a memo.
export function hasDraftChanges(
  draft: WorkflowDraft,
  stored: WorkflowDraft | null,
): boolean {
  return (
    stored !== null &&
    (draft.name !== stored.name ||
      draft.title !== stored.title ||
      draft.description !== stored.description ||
      draft.argumentHint !== stored.argumentHint ||
      draft.body !== stored.body)
  );
}
