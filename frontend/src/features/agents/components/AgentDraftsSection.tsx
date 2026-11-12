import type { JSX } from "solid-js";
import { DraftsPanel } from "~/features/library";
import { settled } from "~/lib/resource";
import {
  agentErrorMessage,
  discardAgentDraft,
  publishAgentDraft,
  useAgentDrafts,
} from "../data";

/** Agents Talos wrote in `~/drafts/agents`. */
export function AgentDraftsSection(): JSX.Element {
  const drafts = useAgentDrafts();
  return (
    <DraftsPanel
      noun="agent"
      kind="agents"
      drafts={settled(drafts) ?? []}
      publish={(draft, digest) => publishAgentDraft(draft.name, digest)}
      discard={(draft) => discardAgentDraft(draft.name)}
      errorMessage={agentErrorMessage}
    />
  );
}
