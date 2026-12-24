import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { Button, Stack, Tabs, toast } from "~/ui";
import { isApiError } from "~/lib/api";
import { useTabParam } from "~/lib/useTabParam";
import { reopenOnboarding } from "~/features/onboarding/data";
import { EndpointsSection } from "../components/EndpointsSection";
import { FallbackChainsSection } from "../components/FallbackChainsSection";
import { ModelAssignments } from "../components/ModelAssignments";

/** Every model is reached through an endpoint; Hephaestus serves none itself. The tab rides in
 *  the URL (`?models=endpoints`), so it can be linked to and the back button undoes a switch. */
const TABS = ["assignments", "endpoints"] as const;

export function ModelsScreen(): JSX.Element {
  const [tab, setTab] = useTabParam("models", TABS, "assignments");

  const runWalkthrough = async (): Promise<void> => {
    try {
      await reopenOnboarding();
    } catch (e) {
      toast.error(
        isApiError(e) ? e.detail : "Unable to open the setup walkthrough.",
      );
    }
  };

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="models"
        actions={
          <Button onClick={() => void runWalkthrough()}>
            Run setup walkthrough
          </Button>
        }
      />

      <Tabs
        items={[
          { value: "assignments", label: "Assignments" },
          { value: "endpoints", label: "Endpoints" },
        ]}
        value={tab()}
        onChange={(v) => setTab(v as (typeof TABS)[number])}
      />

      <Show when={tab() === "assignments"}>
        <ModelAssignments />
      </Show>

      <Show when={tab() === "endpoints"}>
        <Stack gap={6}>
          <EndpointsSection />
          <FallbackChainsSection />
        </Stack>
      </Show>
    </Stack>
  );
}
