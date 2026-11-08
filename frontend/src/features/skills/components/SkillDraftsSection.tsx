import { For, Show, type JSX } from "solid-js";
import { settled } from "~/lib/resource";
import { Button, Panel, StatusFlag, Text, confirm, toast } from "~/ui";
import {
  discardSkillDraft,
  publishSkillDraft,
  skillErrorMessage,
  useSkillDrafts,
} from "../data";
import type { SkillDraft } from "../model";

async function handlePublish(draft: SkillDraft): Promise<void> {
  try {
    const skill = await publishSkillDraft(draft.name);
    toast.success(`Published "${skill.name}".`);
  } catch (err) {
    toast.error(skillErrorMessage(err, `Could not publish "${draft.name}"`));
  }
}

async function handleDiscard(draft: SkillDraft): Promise<void> {
  const ok = await confirm({
    title: `Discard "${draft.name}"?`,
    detail:
      "The draft's folder is deleted. A published skill of the same name stays as it is.",
    confirmLabel: "Discard",
    tone: "alert",
  });
  if (!ok) return;
  try {
    await discardSkillDraft(draft.name);
  } catch (err) {
    toast.error(skillErrorMessage(err, `Could not discard "${draft.name}"`));
  }
}

/** Skills the agent wrote in `~/drafts/skills`. Publishing is what lets Talos
 *  load one; until then the agent never sees it as a skill. */
export function SkillDraftsSection(): JSX.Element {
  const resource = useSkillDrafts();
  const drafts = (): SkillDraft[] => settled(resource) ?? [];

  return (
    <Show when={drafts().length > 0}>
      <Panel
        label="Drafts from Talos"
        meta={
          <Text variant="meta" tone="dim">
            {drafts().length}
          </Text>
        }
        flush
      >
        <For each={drafts()}>
          {(draft) => (
            <div class="flex items-center gap-3 px-4 py-2">
              <span class="flex min-w-0 flex-1 flex-col overflow-hidden">
                <Text variant="body" tone="bright" class="block truncate">
                  {draft.name}
                </Text>
                <Text variant="label" tone="dim" class="block truncate">
                  {draft.description ?? draft.problem}
                </Text>
              </span>
              <Show
                when={draft.problem === null}
                fallback={<StatusFlag status="alert">INVALID</StatusFlag>}
              >
                <Button size="sm" onClick={() => void handlePublish(draft)}>
                  Publish
                </Button>
              </Show>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => void handleDiscard(draft)}
              >
                Discard
              </Button>
            </div>
          )}
        </For>
      </Panel>
    </Show>
  );
}
