import type { JSX } from "@solidjs/web";
import { DraftsPanel } from "~/features/library";
import { failureText } from "~/features/library/model";
import { Resource } from "~/ui";
import {
  discardAgentDraft,
  publishAgentDraft,
  refreshAgentDrafts,
  useAgentDrafts,
} from "../data";

/** Agents Talos wrote in `~/drafts/agents`. */
export function AgentDraftsSection(): JSX.Element {
  const drafts = useAgentDrafts();
  return (
    <Resource
      data={drafts}
      loading={<></>}
      errorMessage="Couldn't load the agent drafts"
      onRetry={refreshAgentDrafts}
    >
      {(rows) => (
        <DraftsPanel
          noun="agent"
          kind="agents"
          drafts={rows()}
          publish={(draft, digest) => publishAgentDraft(draft.name, digest)}
          discard={(draft) => discardAgentDraft(draft.name)}
          errorMessage={(err, what) => failureText(what, err)}
        />
      )}
    </Resource>
  );
}
