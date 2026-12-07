import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { api } from "~/lib/api";
import {
  toRuntimeInfo,
  toServiceHealth,
  type RuntimeDTO,
  type ServiceHealthDTO,
} from "./dto";
import type { RuntimeInfo, ServiceHealth } from "./model";

async function fetchServices(): Promise<ServiceHealth[]> {
  const rows = await api.get<ServiceHealthDTO[]>("/health/services");
  return rows.map(toServiceHealth);
}

async function fetchRuntime(): Promise<RuntimeInfo> {
  return toRuntimeInfo(await api.get<RuntimeDTO>("/runtime"));
}

const getServiceHealth = query(fetchServices, "health-services");
const getRuntime = query(fetchRuntime, "health-runtime");

export function useServiceHealth(): Accessor<ServiceHealth[]> {
  return createMemo(() => getServiceHealth());
}

export function useRuntime(): Accessor<RuntimeInfo> {
  return createMemo(() => getRuntime());
}

export function refreshServiceHealth(): void {
  revalidate(getServiceHealth.key);
}

export function refreshRuntime(): void {
  revalidate(getRuntime.key);
}
