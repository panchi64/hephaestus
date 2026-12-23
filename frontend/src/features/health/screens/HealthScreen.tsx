import { createEffect, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  InstrumentBand,
  Resource,
  Stack,
  StatusFlag,
  type TextTone,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { clockTime } from "~/lib/format";
import { createSettled } from "~/lib/settled";
import {
  refreshRuntime,
  refreshServiceHealth,
  useRuntime,
  useServiceHealth,
} from "../data";
import type { ServiceHealth } from "../model";
import { RuntimeCard } from "../components/RuntimeCard";
import { ServiceGrid } from "../components/ServiceGrid";
import { ServiceDrawer } from "../components/ServiceDrawer";
import {
  healthFlag,
  overallHealth,
  serviceCount,
  type OverallHealth,
} from "../components/status";

const overallTone: Record<OverallHealth, TextTone> = {
  nominal: "bright",
  warn: "warn",
  alert: "alert",
};

export function HealthScreen(): JSX.Element {
  const services = useServiceHealth();
  const runtime = useRuntime();
  const settledServices = createSettled(services);
  const settledRuntime = createSettled(runtime);
  const [checkedAt, setCheckedAt] = createSignal(new Date().toISOString());
  const [refreshing, setRefreshing] = createSignal(false);
  const [drawerSvc, setDrawerSvc] = createSignal<ServiceHealth | null>(null);

  // Revalidation returns nothing to await, so "Checking…" ends once both reads have
  // landed again since the click, whether they succeeded or failed.
  let from: [number, number] | undefined;
  function refresh() {
    if (from) return;
    from = [settledServices.landed(), settledRuntime.landed()];
    setRefreshing(true);
    refreshServiceHealth();
    refreshRuntime();
  }
  createEffect(
    () => [settledServices.landed(), settledRuntime.landed()] as const,
    ([services, runtime]) => {
      if (!from || services <= from[0] || runtime <= from[1]) return;
      from = undefined;
      setRefreshing(false);
      setCheckedAt(new Date().toISOString());
    },
  );

  // After a failed read the earlier rows no longer say how things stand.
  const rows = () =>
    settledServices.failed() ? [] : (settledServices.value() ?? []);
  const overall = () => overallHealth(rows());
  const count = () =>
    serviceCount(rows().filter((r) => r.kind === "capability"));
  // A failed endpoint is at most a warning, as in `overallHealth`.
  const warnings = () =>
    count().warnings +
    rows().filter((r) => r.kind === "endpoint" && r.status === "alert").length;

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="health"
        status={
          <Show when={rows().length}>
            <StatusFlag
              status={healthFlag[overall()]}
              dot={overall() !== "nominal"}
            >
              {overall().toUpperCase()}
            </StatusFlag>
          </Show>
        }
        actions={
          <Button
            variant="ghost"
            leading="refresh"
            onClick={refresh}
            disabled={refreshing()}
          >
            {refreshing() ? "Checking…" : "Refresh"}
          </Button>
        }
      />

      <Resource data={runtime} onRetry={refreshRuntime}>
        {(info) => <RuntimeCard runtime={info()} />}
      </Resource>

      <Resource
        data={services}
        onRetry={refreshServiceHealth}
        loadingLabel="Checking services"
        isEmpty={(s) => s.length === 0}
        emptyMessage="No services"
      >
        {(all) => (
          <Stack gap={6}>
            <InstrumentBand
              items={[
                {
                  label: "Overall",
                  value: overall().toUpperCase(),
                  tone: overallTone[overall()],
                },
                {
                  label: "Nominal",
                  value: `${count().nominal} / ${count().active}`,
                },
                {
                  label: "Alerts",
                  value: String(count().alerts),
                  tone: count().alerts > 0 ? "alert" : "dim",
                },
                {
                  label: "Warnings",
                  value: String(warnings()),
                  tone: warnings() > 0 ? "warn" : "dim",
                },
                { label: "Last check", value: clockTime(checkedAt()) },
              ]}
            />
            <ServiceGrid
              label="Capabilities"
              services={all().filter((s) => s.kind === "capability")}
              onSelect={setDrawerSvc}
            />
            <Show when={all().some((s) => s.kind === "endpoint")}>
              <ServiceGrid
                label="Model endpoints"
                services={all().filter((s) => s.kind === "endpoint")}
                onSelect={setDrawerSvc}
              />
            </Show>
          </Stack>
        )}
      </Resource>

      <ServiceDrawer svc={drawerSvc()} onClose={() => setDrawerSvc(null)} />
    </Stack>
  );
}
