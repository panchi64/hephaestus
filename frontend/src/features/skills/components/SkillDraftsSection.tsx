import type { JSX } from "solid-js";
import { DraftsPanel } from "~/features/library";
import { settled } from "~/lib/resource";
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
    <DraftsPanel
      noun="skill"
      kind="skills"
      drafts={settled(drafts) ?? []}
      publish={(draft, digest) => publishSkillDraft(draft.name, digest)}
      discard={(draft) => discardSkillDraft(draft.name)}
      errorMessage={skillErrorMessage}
    />
  );
}
