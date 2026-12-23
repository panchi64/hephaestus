import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useSettingsRoute } from "~/app/settings-dialog/useSettingsRoute";
import { Combobox, Text, cx, errorText, toast } from "~/ui";
import {
  decodeModelValue,
  effectiveValue,
  endpointsLanded,
  endpointsListing,
  modelPickerGroups,
  modelsRefreshing,
  refreshEndpoints,
  refreshModels,
  refreshRoles,
  rolesLanded,
  rolesListing,
  setSelectedModel,
} from "~/lib/stores/models";

/** Which model the next turn runs on: every instance is a view of the backend's one `main`
 *  role binding, not a per-surface preference. In the composer's status bar it gives way
 *  first when narrow, since a model id can be long. */
export function ModelPicker(props: { class?: string }): JSX.Element {
  const settings = useSettingsRoute();
  // What the trigger says with no model to name: "none" only once the backend has said so.
  const unnamed = (): string => {
    if (rolesListing()) return "No model";
    return rolesLanded() > 0 ? "Models unavailable" : "Loading models";
  };
  const nothingToPick = (): string => {
    if (endpointsListing()) return "No models. Add an endpoint first.";
    return endpointsLanded() > 0
      ? "Couldn't load your models. Close this and open it to try again."
      : "Loading models";
  };
  const pick = (value: string): void => {
    void setSelectedModel(decodeModelValue(value)).catch((err: unknown) =>
      toast.error(`Couldn't change the chat model: ${errorText(err)}`),
    );
  };
  return (
    <div
      class={cx(
        "flex min-w-0 max-w-44 items-center sm:max-w-56 @max-composer-tight/composer:max-w-28",
        props.class,
      )}
    >
      <Combobox
        cell
        // The popover root is `inline-flex`, which won't shrink below its content
        // unless told it may: the cap above would clip, not truncate.
        class="min-w-0"
        groups={modelPickerGroups()}
        value={effectiveValue()}
        onChange={pick}
        onOpen={() => {
          // The catalog may have gained an endpoint, and an endpoint a model; neither
          // read implies the other.
          refreshEndpoints();
          refreshModels();
          if (!rolesListing()) refreshRoles();
        }}
        align="right"
        placeholder={unnamed()}
        searchPlaceholder="Search models…"
        emptyHint={nothingToPick()}
        emptyAction={
          endpointsListing()
            ? {
                label: "Open Settings → Models",
                onClick: () => settings.show("models"),
              }
            : undefined
        }
        aria-label="Active model"
      />
      <Show when={modelsRefreshing()}>
        <Text variant="micro" tone="dim" class="shrink-0 pr-3">
          Checking…
        </Text>
      </Show>
    </div>
  );
}
