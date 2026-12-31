import type { ThemeMode } from "./theme-store";

/** The accent tokens, by their CSS custom-property name minus the `--`. The list is closed:
 *  each is a meaning (§5.2), and the operator chooses only the hue it wears. */
export type AccentToken =
  | "accent"
  | "accent-nominal"
  | "accent-warn"
  | "accent-alert"
  | "accent-info"
  | "accent-queue"
  | "accent-command";

export interface AccentTokenSpec {
  token: AccentToken;
  label: string;
  /** What this accent means, which stays fixed whatever its hue. */
  description: string;
  /** The text set on it, for an accent that is a fill. The others are drawn on the page. */
  text?: string;
}

/** `--on-command` in tokens.css. */
export const ON_COMMAND = "#ffffff";

/** Render order for the editor: the signature first, then the semantics in §5's order. */
export const ACCENT_TOKENS: readonly AccentTokenSpec[] = [
  {
    token: "accent",
    label: "Signature",
    description:
      "Primary focus — the live run, the awaiting-approval card. At most one per screen.",
  },
  {
    token: "accent-nominal",
    label: "Nominal",
    description: "Healthy, complete, connected.",
  },
  {
    token: "accent-warn",
    label: "Warning",
    description: "Degraded, nearing a limit, needs attention but not action.",
  },
  {
    token: "accent-alert",
    label: "Alert",
    description: "Failed, blocked, or genuinely wrong.",
  },
  {
    token: "accent-info",
    label: "Info",
    description: "Live data and secondary signal — streaming, in flight.",
  },
  {
    token: "accent-queue",
    label: "Queued",
    description:
      "Waiting in line for capacity — work that has not started yet.",
  },
  {
    token: "accent-command",
    label: "Command",
    description: "The highlight on a slash command or skill, under white text.",
    text: ON_COMMAND,
  },
];

/** The shipped value of every accent, per mode: the hexes tokens.css declares, which
 *  `accents.test.ts` holds them to. Repeated because the cascade can't be asked for a
 *  default once the no-flash script has applied the overrides over it. */
export const ACCENT_DEFAULTS: Record<ThemeMode, Record<AccentToken, string>> = {
  phosphor: {
    accent: "#34d67f",
    "accent-nominal": "#34d67f",
    "accent-warn": "#f2a93b",
    "accent-alert": "#ff5c5c",
    "accent-info": "#5aa2ff",
    "accent-queue": "#b48cff",
    "accent-command": "#2e68ff",
  },
  paper: {
    accent: "#0b3d91",
    "accent-nominal": "#0e7a46",
    "accent-warn": "#9a6510",
    "accent-alert": "#c0342b",
    "accent-info": "#0f5fa8",
    "accent-queue": "#6a3fb5",
    "accent-command": "#0b3d91",
  },
};

/** The set, for validating whatever comes back out of localStorage. */
export const ACCENT_TOKEN_NAMES: readonly AccentToken[] = ACCENT_TOKENS.map(
  (spec) => spec.token,
);

export function isAccentToken(value: string): value is AccentToken {
  return (ACCENT_TOKEN_NAMES as readonly string[]).includes(value);
}
