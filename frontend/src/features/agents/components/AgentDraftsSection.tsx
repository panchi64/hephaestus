import { Errored, Loading } from "solid-js";
import type { JSX } from "@solidjs/web";
import { DraftsPanel } from "~/features/library";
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
    <Errored fallback={<></>}>
      <Loading>
        <DraftsPanel
          noun="agent"
          kind="agents"
          drafts={drafts()}
          publish={(draft, digest) => publishAgentDraft(draft.name, digest)}
          discard={(draft) => discardAgentDraft(draft.name)}
          errorMessage={agentErrorMessage}
        />
      </Loading>
    </Errored>
  );
}
