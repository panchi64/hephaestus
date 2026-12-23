import type { JSX } from "@solidjs/web";
import { StatusFlag } from "~/ui";
import type { EndpointDiscovery } from "~/lib/stores/models";

/** How many models an endpoint contributes. `EndpointHealthFlag` says whether it answers;
 *  this says whether it's any use. */
export function EndpointDiscoveryFlag(props: {
  discovery: EndpointDiscovery;
}): JSX.Element {
  const status = (): "idle" | "warn" | "alert" => {
    if (props.discovery.status === "live") return "idle";
    if (props.discovery.status === "default-only") return "warn";
    return "alert";
  };
  const label = (): string => {
    const { status: s, discovered } = props.discovery;
    if (s === "live")
      return `${discovered} ${discovered === 1 ? "Model" : "Models"}`;
    if (s === "default-only") return "Default only";
    return "No models";
  };
  return <StatusFlag status={status()}>{label()}</StatusFlag>;
}
