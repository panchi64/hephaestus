import { For, Show, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Panel, StatusFlag, Text, confirm, toast } from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import {
  fetchDraftReview,
  isStaleDraft,
  type DraftKindPath,
  type DraftReview,
} from "../review";
import { DraftReviewDialog } from "./DraftReviewDialog";

/** One thing Talos drafted in `~/drafts`, as a drafts panel lists it. */
export interface DraftRow {
  name: string;
  /** Null when the draft can't be read; `problem` says why. */
  description: string | null;
  problem: string | null;
}

interface DraftsPanelProps<T extends DraftRow> {
  /** What a draft becomes once published, singular: "skill", "agent". */
  noun: string;
  /** The route the kind's drafts live under. */
  kind: DraftKindPath;
  drafts: T[];
  /** Publish the draft whose review had `digest`. */
  publish: (draft: T, digest: string) => Promise<unknown>;
  discard: (draft: T) => Promise<void>;
  errorMessage: (err: unknown, fallback: string) => string;
}

/** Drafts Talos wrote for the operator to read and publish. Publishing is what lets
 *  the agent use one; until then it is a file in its drafts folder and nothing more.
 *  Publish goes through a review, and publishes only the bytes that review showed. */
export function DraftsPanel<T extends DraftRow>(
  props: DraftsPanelProps<T>,
): JSX.Element {
  const [reviewing, setReviewing] = createSignal<{
    draft: T;
    review: DraftReview;
  } | null>(null);
  const saves = createFormSave(reviewing);

  const openReview = async (draft: T): Promise<void> => {
    try {
      setReviewing({
        draft,
        review: await fetchDraftReview(props.kind, draft.name),
      });
    } catch (err) {
      toast.error(props.errorMessage(err, `Couldn't read "${draft.name}"`));
    }
  };

  const publish = async (draft: T, review: DraftReview): Promise<void> => {
    const sent = saves.start();
    if (!sent) return;
    try {
      await props.publish(draft, review.digest);
      if (sent.here()) setReviewing(null);
      toast.success(`Published "${draft.name}".`);
    } catch (err) {
      if (isStaleDraft(err)) {
        toast.error(
          `"${draft.name}" changed since you reviewed it. Review it again.`,
        );
        if (sent.here()) await openReview(draft);
      } else {
        toast.error(
          props.errorMessage(err, `Couldn't publish "${draft.name}"`),
        );
      }
    } finally {
      sent.done();
    }
  };

  const discard = async (draft: T): Promise<void> => {
    const ok = await confirm({
      title: `Discard "${draft.name}"?`,
      detail: `The draft is deleted. A published ${props.noun} of the same name stays as it is.`,
      confirmLabel: "Discard",
      tone: "alert",
    });
    if (!ok) return;
    try {
      await props.discard(draft);
    } catch (err) {
      toast.error(props.errorMessage(err, `Couldn't discard "${draft.name}"`));
    }
  };

  return (
    <Show when={props.drafts.length > 0}>
      <Panel
        label="Drafts from Talos"
        meta={
          <Text variant="meta" tone="dim">
            {props.drafts.length}
          </Text>
        }
        flush
      >
        <For each={props.drafts}>
          {(draft) => (
            <div class="flex items-center gap-3 px-4 py-2">
              <span class="flex min-w-0 flex-1 flex-col overflow-hidden">
                <Text variant="body" tone="bright" class="block truncate">
                  {draft.name}
                </Text>
                <Text variant="caption" tone="dim" class="block truncate">
                  {draft.description ?? draft.problem}
                </Text>
              </span>
              <Show
                when={draft.problem === null}
                fallback={<StatusFlag status="alert">INVALID</StatusFlag>}
              >
                <Button size="sm" onClick={() => void openReview(draft)}>
                  Publish
                </Button>
              </Show>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => void discard(draft)}
              >
                Discard
              </Button>
            </div>
          )}
        </For>
      </Panel>
      <DraftReviewDialog
        noun={props.noun}
        review={reviewing()?.review ?? null}
        publishing={saves.saving()}
        onPublish={(review) => {
          const current = reviewing();
          if (current) void publish(current.draft, review);
        }}
        onClose={() => setReviewing(null)}
      />
    </Show>
  );
}
