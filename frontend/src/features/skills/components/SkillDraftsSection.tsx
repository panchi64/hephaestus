import type { JSX } from "@solidjs/web";
import { DraftsPanel } from "~/features/library";
import { failureText } from "~/features/library/model";
import { Resource } from "~/ui";
import {
  discardSkillDraft,
  publishSkillDraft,
  refreshSkillDrafts,
  useSkillDrafts,
} from "../data";

/** Skills Talos wrote in `~/drafts/skills`. */
export function SkillDraftsSection(): JSX.Element {
  const drafts = useSkillDrafts();
  return (
    <Resource
      data={drafts}
      loading={<></>}
      errorMessage="Couldn't load the skill drafts"
      onRetry={refreshSkillDrafts}
    >
      {(rows) => (
        <DraftsPanel
          noun="skill"
          kind="skills"
          drafts={rows()}
          publish={(draft, digest) => publishSkillDraft(draft.name, digest)}
          discard={(draft) => discardSkillDraft(draft.name)}
          errorMessage={(err, what) => failureText(what, err)}
        />
      )}
    </Resource>
  );
}
