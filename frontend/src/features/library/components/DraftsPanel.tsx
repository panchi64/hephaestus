import { For, Show, type JSX } from "solid-js";
import { Button, Panel, StatusFlag, Text, confirm, toast } from "~/ui";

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
  drafts: T[];
  publish: (draft: T) => Promise<unknown>;
  discard: (draft: T) => Promise<void>;
  errorMessage: (err: unknown, fallback: string) => string;
}

/** Drafts Talos wrote for the operator to read and publish. Publishing is what lets
 *  the agent use one; until then it is a file in its drafts folder and nothing more. */
export function DraftsPanel<T extends DraftRow>(
  props: DraftsPanelProps<T>,
): JSX.Element {
  const publish = async (draft: T): Promise<void> => {
    try {
      await props.publish(draft);
      toast.success(`Published "${draft.name}".`);
    } catch (err) {
      toast.error(props.errorMessage(err, `Could not publish "${draft.name}"`));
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
      toast.error(props.errorMessage(err, `Could not discard "${draft.name}"`));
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
                <Text variant="label" tone="dim" class="block truncate">
                  {draft.description ?? draft.problem}
                </Text>
              </span>
              <Show
                when={draft.problem === null}
                fallback={<StatusFlag status="alert">INVALID</StatusFlag>}
              >
                <Button size="sm" onClick={() => void publish(draft)}>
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
    </Show>
  );
}
