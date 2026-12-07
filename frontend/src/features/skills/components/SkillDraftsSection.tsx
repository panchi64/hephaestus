import { Errored, Loading } from "solid-js";
import type { JSX } from "@solidjs/web";
import { DraftsPanel } from "~/features/library";
import {
  discardSkillDraft,
  publishSkillDraft,
  skillErrorMessage,
  useSkillDrafts,
} from "../data";

/** Skills Talos wrote in `~/drafts/skills`. */
export function SkillDraftsSection(): JSX.Element {
  const drafts = useSkillDrafts();
  return (
    <Errored fallback={<></>}>
      <Loading>
        <DraftsPanel
          noun="skill"
          kind="skills"
          drafts={drafts()}
          publish={(draft, digest) => publishSkillDraft(draft.name, digest)}
          discard={(draft) => discardSkillDraft(draft.name)}
          errorMessage={skillErrorMessage}
        />
      </Loading>
    </Errored>
  );
}
