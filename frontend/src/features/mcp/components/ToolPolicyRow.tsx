import type { JSX } from "@solidjs/web";
import {
  ExpandableText,
  Icon,
  Text,
  Toggle,
  Tooltip,
  type IconName,
} from "~/ui";

/** One external tool or connector action, with whether it is offered and whether it may
 *  run without asking. Wraps, so its switches stay on screen in a narrow window. */
export function ToolPolicyRow(props: {
  name: string;
  icon: IconName;
  description: string;
  /** A connector action's HTTP method. */
  method?: string;
  enabled: boolean;
  trusted: boolean;
  trustHint: string;
  offeredHint: string;
  onChange: (patch: { enabled?: boolean; trusted?: boolean }) => void;
}): JSX.Element {
  return (
    <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-3 py-2 hover:bg-raised">
      <span class="flex min-w-0 items-center gap-2">
        <Icon name={props.icon} class="shrink-0 text-mark" />
        <Text variant="label" class="min-w-0 break-all">
          {props.name}
        </Text>
        <Text variant="micro" tone="dim">
          {props.method}
        </Text>
      </span>
      <div class="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2">
        <ExpandableText
          text={props.description}
          limit={110}
          variant="caption"
          tone="dim"
          class="max-w-xs"
        />
        <Tooltip label={props.trustHint} side="left">
          <Toggle
            label={props.trusted ? "Trusted" : "Asks first"}
            checked={props.trusted}
            disabled={!props.enabled}
            onChange={(trusted) => props.onChange({ trusted })}
          />
        </Tooltip>
        <Tooltip label={props.offeredHint} side="left">
          <Toggle
            label="Enabled"
            checked={props.enabled}
            onChange={(enabled) => props.onChange({ enabled })}
          />
        </Tooltip>
      </div>
    </div>
  );
}
