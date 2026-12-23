import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Drawer, Field, Stack, StatusFlag, Text } from "~/ui";
import { dateTime } from "~/lib/format";
import { sectionHeading, type SectionId } from "~/app/settings-dialog/sections";
import { useSettingsRoute } from "~/app/settings-dialog/useSettingsRoute";
import type { ServiceHealth } from "../model";
import { openableSection } from "../remediation";
import { healthFlag } from "./status";

/** One service's backend-decided status, and where to fix it when there is a fix. */
export function ServiceDrawer(props: {
  svc: ServiceHealth | null;
  onClose: () => void;
}): JSX.Element {
  const settings = useSettingsRoute();
  const fix = (section: SectionId) => {
    props.onClose();
    if (settings.open()) settings.select(section);
    else settings.show(section);
  };

  return (
    <Drawer
      open={props.svc !== null}
      onClose={props.onClose}
      title={props.svc?.label ?? ""}
      dirty={false}
    >
      <Show when={props.svc}>
        {(svc) => (
          <Stack gap={4}>
            <StatusFlag status={healthFlag[svc().status]} dot>
              {svc().status.toUpperCase()}
            </StatusFlag>
            <Text variant="body">{svc().detail}</Text>
            <Show when={svc().checkedAt}>
              {(at) => <Field label="Last tested" value={dateTime(at())} />}
            </Show>
            <Show when={svc().critical}>
              <Text variant="caption" tone="dim">
                Talos can't answer without this.
              </Text>
            </Show>
            <Show when={svc().remediationSection}>
              {(id) => (
                <Button
                  variant="default"
                  trailing="arrow-right"
                  onClick={() => fix(openableSection(id()))}
                >
                  {`Open Settings → ${sectionHeading(openableSection(id()))?.label}`}
                </Button>
              )}
            </Show>
          </Stack>
        )}
      </Show>
    </Drawer>
  );
}
