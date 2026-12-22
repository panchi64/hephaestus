/** Home's data contract. Every type mirrors a backend shape (`GET /overview`, `GET /runs`). */

import type { ChatActivity } from "~/lib/runState";
import type { ActionTone } from "~/ui";

/** A single labelled telemetry cell in the system strip. */
export interface SystemStat {
  label: string;
  value: string;
}

/** A capability's backend-decided health. The backend owns the policy (what
 *  counts as nominal/degraded/down) and the remediation target; the frontend
 *  only renders it. Mirrors the overview `Capability`. */
export interface CapabilityHealth {
  /** Stable id: a capability key such as `chat_model` or a notification channel's. */
  key: string;
  label: string;
  /** `off`: not set up or switched off by the operator, which is not a fault. */
  status: "nominal" | "warn" | "alert" | "off";
  detail: string;
  /** A capability the workspace cannot function without — drives overall status. */
  critical: boolean;
  /** The settings section that fixes it, when there is one. */
  remediationSection?: string;
}

/** The home overview aggregate — the single source of truth the launchpad reads
 *  for its facts band and capability health. */
export interface Overview {
  version: string;
  endpointCount: number;
  conversationCount: number;
  memoryCount: number;
  capabilities: CapabilityHealth[];
}

/** A run still in flight. */
export interface ActiveRun {
  id: string;
  label: string;
  status: ChatActivity;
  awaitingKind?: ActionTone;
  /** When the run actually began, ISO-8601. Absent while it is queued, which is a
   *  different fact from "started just now". */
  startedAt?: string;
  /** Absent for a run with no thread. */
  conversationId?: string;
}
