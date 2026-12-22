import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  ASSET_IDS,
  Button,
  Composer,
  confirm,
  EmptyState,
  PageHeader,
  Resource,
  Stack,
  Text,
} from "~/ui";
import { useSettingsRoute } from "~/app/settings-dialog/useSettingsRoute";
import { refreshEndpoints, useEndpoints } from "~/lib/stores/models";
import { createCompareController } from "./data";
import { ComparePaneView } from "./ComparePane";

/** One message fanned to two models, their answers streaming side by side. Each pane is
 *  an ephemeral backend thread, so the comparison can run over several turns. */
export function CompareScreen(): JSX.Element {
  const compare = createCompareController();
  const endpoints = useEndpoints();
  const settings = useSettingsRoute();

  const reset = async () => {
    const agreed = await confirm({
      title: "Start a new comparison?",
      detail: "Both transcripts are deleted.",
      confirmLabel: "New comparison",
      tone: "alert",
    });
    if (agreed) compare.reset();
  };

  return (
    <Stack gap={6}>
      <PageHeader
        title="Compare"
        subtitle="Run the same prompt across two models, side by side."
        assetId={ASSET_IDS.compare}
      />
      <Resource
        data={endpoints}
        onRetry={refreshEndpoints}
        errorMessage="Couldn't load the models."
        isEmpty={(all) => all?.length === 0}
        empty={
          <EmptyState
            icon="compare"
            message="No endpoints"
            hint="Comparing needs a model. Add an endpoint first."
            action={
              <Button onClick={() => settings.show("models")}>
                Open Settings → Models
              </Button>
            }
          />
        }
      >
        {() => (
          <div class="flex h-[70vh] min-h-[28rem] flex-col gap-3">
            <div class="flex items-center justify-between gap-3">
              <Text variant="caption" tone="dim" class="min-w-0">
                One message goes to both models at once, so load both in your
                inference server (e.g. LM Studio) first. These threads are
                scratch and stay out of your thread list.
              </Text>
              <Show when={compare.started()}>
                <Button
                  variant="ghost"
                  size="sm"
                  leading="refresh"
                  onClick={() => void reset()}
                >
                  New comparison
                </Button>
              </Show>
            </div>

            <div class="flex min-h-0 flex-1 flex-col gap-3 lg:flex-row">
              <ComparePaneView pane={compare.panes[0]} label="Model A" />
              <ComparePaneView pane={compare.panes[1]} label="Model B" />
            </div>

            <Composer
              disabled={compare.sending() || !compare.ready()}
              streaming={compare.sending()}
              onStop={() => void compare.cancel()}
              onSend={(text, ids) => compare.send(text, ids)}
              placeholder={
                compare.ready()
                  ? "Message both models…"
                  : "Select a model in each pane to begin…"
              }
              storageKey="compare:prompt"
            />
          </div>
        )}
      </Resource>
    </Stack>
  );
}
