import { For, Show, type Accessor } from "solid-js";
import { Dynamic, type JSX } from "@solidjs/web";
import { useSettingsRoute } from "~/app/settings-dialog/useSettingsRoute";
import { serviceCount } from "~/features/health/components/status";
import { openableSection } from "~/features/health/remediation";
import { Marquee, Resource, StatusDot, Text, Tooltip } from "~/ui";
import { unconfigured } from "../activity";
import type { CapabilityHealth, Overview, SystemStat } from "../model";

/** Ambient facts and a nominal count, then the degraded capabilities in their tone and
 *  the ones the operator hasn't set up dim, so the footer is grayscale unless something
 *  is wrong (§10.15). */
export function SystemFooter(props: {
  overview: Accessor<Overview>;
  /** The degraded capabilities, alerts first, as the screen already derived them. */
  degraded: CapabilityHealth[];
  onRetry: () => void;
  band: (o: Overview) => SystemStat[];
}): JSX.Element {
  const settings = useSettingsRoute();
  return (
    <footer class="px-4">
      <Resource
        data={props.overview}
        onRetry={props.onRetry}
        errorMessage="Couldn't load system status"
        loading={<span class="block h-4" />}
      >
        {(o) => {
          const lit = () => props.degraded;
          const count = () => serviceCount(o().capabilities);
          const listed = () => [...lit(), ...unconfigured(o().capabilities)];
          return (
            <div class="flex flex-col gap-2">
              <div class="flex min-w-0 items-center justify-between gap-6">
                <Marquee class="min-w-0 flex-1" speed={32}>
                  <div class="flex items-center gap-4">
                    <For each={props.band(o())}>
                      {(stat) => (
                        <Text
                          variant="micro"
                          tone="dim"
                          class="whitespace-nowrap"
                        >
                          {`${stat.label} ${stat.value}`}
                        </Text>
                      )}
                    </For>
                  </div>
                </Marquee>
                <Text variant="micro" tone="dim" class="shrink-0 uppercase">
                  {`${count().nominal} of ${count().active} nominal`}
                </Text>
              </div>
              {/* Reasons stay on hover: a wall of them would outweigh the page. */}
              <Show when={listed().length}>
                <ul class="flex flex-wrap gap-x-4 gap-y-1">
                  <For each={listed()}>
                    {(cap) => (
                      <li>
                        <Tooltip label={cap.detail}>
                          <Dynamic
                            component={
                              cap.remediationSection ? "button" : "span"
                            }
                            type={cap.remediationSection ? "button" : undefined}
                            onClick={
                              cap.remediationSection
                                ? () =>
                                    settings.show(
                                      openableSection(cap.remediationSection!),
                                    )
                                : undefined
                            }
                            class={
                              cap.remediationSection
                                ? "flex cursor-pointer items-center gap-2 hover:underline"
                                : "flex items-center gap-2"
                            }
                          >
                            <Show
                              when={cap.status === "off" ? null : cap.status}
                            >
                              {(status) => <StatusDot status={status()} />}
                            </Show>
                            <Text
                              variant="micro"
                              tone={
                                cap.status === "alert"
                                  ? "alert"
                                  : cap.status === "warn"
                                    ? "warn"
                                    : "dim"
                              }
                              class="uppercase"
                            >
                              {cap.label}
                            </Text>
                          </Dynamic>
                        </Tooltip>
                      </li>
                    )}
                  </For>
                </ul>
              </Show>
            </div>
          );
        }}
      </Resource>
    </footer>
  );
}
