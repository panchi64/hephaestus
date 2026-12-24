import { createMemo, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  errorText,
  Frames,
  ProgressBar,
  Row,
  Stack,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { triggerReindex, useEmbeddingHealth, useReindexStatus } from "../data";

/** The search & memory model's live readouts: recall health and the re-index that runs
 *  after a model change. The backend decides both. */
export interface EmbeddingRoleControlsProps {
  /** Whether any endpoint is bound to the embedding role. */
  bound: boolean;
}

export function EmbeddingRoleControls(
  props: EmbeddingRoleControlsProps,
): JSX.Element {
  const health = useEmbeddingHealth();
  const reindex = useReindexStatus();

  const running = createMemo(() => reindex()?.state === "running");
  const progress = () => {
    const r = reindex();
    return r && running() && r.total > 0 ? r : null;
  };

  const reembed = async () => {
    try {
      await triggerReindex();
      toast.success("Re-embedding started.");
    } catch (e) {
      toast.error(`Couldn't start re-embedding. ${errorText(e)}`);
    }
  };

  const statusLine = createMemo<string>(() => {
    const r = reindex();
    if (r?.state === "running") return "Re-indexing…";
    if (r?.state === "done")
      return `RE-EMBEDDED ${r.memories} MEMORIES · ${r.messages} MESSAGES`;
    if (r?.state === "degraded")
      return (r.detail ?? "no search & memory model configured").toUpperCase();
    if (r?.state === "error") return "Re-embed failed";
    return "Re-embed after changing the search & memory model.";
  });

  return (
    <Stack gap={2}>
      {/* The backend owns the verdict; we only render it. */}
      <Show when={health()?.status === "warn"}>
        <StatusFlag status="warn">
          {(health()?.detail ?? "keyword-only recall").toUpperCase()}
        </StatusFlag>
      </Show>

      <Row align="center" justify="between" gap={2}>
        <Row align="center" gap={2}>
          {/* Until it has counted what there is to do. */}
          <Show when={running() && progress() === null}>
            <Frames class="text-warn" />
          </Show>
          <Text variant="micro" tone={running() ? "warn" : "dim"}>
            {statusLine()}
          </Text>
        </Row>
        <Button
          variant="ghost"
          size="sm"
          leading="refresh"
          disabled={running() || !props.bound}
          onClick={() => void reembed()}
        >
          Re-embed
        </Button>
      </Row>
      <Show when={progress()}>
        {(at) => (
          <ProgressBar
            value={(at().done / at().total) * 100}
            aria-label="Re-indexing"
          />
        )}
      </Show>
    </Stack>
  );
}
