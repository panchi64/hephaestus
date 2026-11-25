import { Show, splitProps, type JSX } from "solid-js";
import { Dynamic } from "solid-js/web";
import { cx } from "../cx";
import { Icon, type IconProps } from "../primitives/Icon";
import { Ellipsis } from "./Ellipsis";
import { Frames } from "./Frames";
import { safeHref } from "./markdownLinks";

export type ButtonVariant = "primary" | "default" | "ghost" | "danger";
export type ButtonSize = "sm" | "md" | "lg";

export interface ButtonProps extends Omit<
  JSX.ButtonHTMLAttributes<HTMLButtonElement>,
  "type"
> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  leading?: IconProps["name"];
  trailing?: IconProps["name"];
  /** Overrides the size-derived icon px — for icon-only buttons that should
   *  fill the control height rather than sit at the default text-scale size. */
  iconSize?: number;
  /** Renders as an anchor when set (router intercepts for SPA nav). */
  href?: string;
  /** With `href`: the link leaves the app, so it opens in a new tab. Only `http`,
   *  `https` and `mailto` addresses are linked. */
  external?: boolean;
  type?: "button" | "submit" | "reset";
  block?: boolean;
  /** Pressed/toggled state for a `variant="ghost"` control acting as a toggle
   *  (font-size step, wrap, keeper pin, …) — swaps the variant's resting `dim`
   *  tone for `bright` so brightness alone carries the state, matching the
   *  rest of the design system's color discipline. Pair with `aria-pressed`.
   *  No effect on other variants. */
  active?: boolean;
  /** An action this button started is still running. Swaps the leading icon for the
   *  throbber and disables the control: a second press during a slow action is at
   *  best a wasted round trip, at worst a duplicate write. */
  pending?: boolean;
  /** The label while `pending` ("Unlocking"), without an ellipsis: the stepped
   *  ellipsis replaces the throbber as the working indicator. */
  pendingLabel?: string;
}

/* `primary` is an inverted Swiss-modernist slab — the brightest thing in its
   region, which is the whole signal. It deliberately carries NO accent halo:
   attention is drawn by luminance, not hue (§1.3, §5), and a green glow on the
   Send button would have been the loudest thing on a chat screen whose composer
   is intentionally neutral. Every other variant is quiet — no fill, and a
   hairline only where the control's edge is its affordance. */
const variantClass: Record<ButtonVariant, string> = {
  primary: "bg-bright text-bg hover:opacity-90",
  default: "border border-line text-text hover:bg-raised hover:text-bright",
  ghost: "text-dim hover:bg-raised hover:text-bright",
  danger:
    "border border-alert/40 text-alert hover:bg-raised hover:border-alert",
};

/** `variant="ghost"` while `active` — the whole class string is swapped rather
 *  than appending `text-bright` alongside `text-dim`, so the two never fight
 *  over cascade order. */
const GHOST_ACTIVE_CLASS = "bg-raised text-bright hover:text-bright";

/* Sans, sentence case (§2): a button label is the interface speaking. The composer's
   commit keys are the machine's, and are `.heph-send`, not a size here.

   The type family lives here, not in the shared base: two `font-*` utilities on one
   node resolve by stylesheet order, not by which was meant. */
const sizeClass: Record<ButtonSize, string> = {
  sm: "h-6 px-2 gap-1 text-label font-sans font-medium",
  md: "h-8 px-3 gap-2 text-body font-sans font-medium",
  lg: "h-10 px-4 gap-2 text-body font-sans font-medium",
};

// Icons scale with the button so a larger control reads as larger, not padded.
const iconSize: Record<ButtonSize, number> = {
  sm: 12,
  md: 12,
  lg: 16,
};

/** Foundational control. Cosmetic differences are the `variant`/`size` props —
 *  never a forked component. */
export function Button(props: ButtonProps): JSX.Element {
  const [local, rest] = splitProps(props, [
    "variant",
    "size",
    "leading",
    "trailing",
    "iconSize",
    "href",
    "external",
    "type",
    "block",
    "active",
    "pending",
    "pendingLabel",
    "disabled",
    "class",
    "children",
  ]);
  const variant = () => local.variant ?? "default";
  // Pulled out of `rest` on purpose: `rest` is spread *after* these attributes, so a
  // `disabled` left in it would overwrite the one `pending` derives — with `undefined`,
  // re-enabling the control mid-action.
  const disabled = () => local.pending || local.disabled || undefined;
  // An outbound address may come from data, so it clears the answer links' scheme
  // allowlist or the control is no link at all. An in-app path is the caller's own.
  const href = () =>
    local.external ? (safeHref(local.href) ?? undefined) : local.href;
  return (
    <Dynamic
      component={href() ? "a" : "button"}
      href={href()}
      target={href() && local.external ? "_blank" : undefined}
      rel={href() && local.external ? "noreferrer noopener" : undefined}
      type={href() ? undefined : (local.type ?? "button")}
      disabled={href() ? undefined : disabled()}
      aria-disabled={href() && disabled() ? "true" : undefined}
      aria-busy={local.pending || undefined}
      class={cx(
        "inline-flex items-center justify-center whitespace-nowrap transition-colors",
        "disabled:cursor-not-allowed disabled:opacity-40",
        local.active && variant() === "ghost"
          ? GHOST_ACTIVE_CLASS
          : variantClass[variant()],
        sizeClass[local.size ?? "md"],
        local.block && "w-full",
        local.class,
      )}
      {...rest}
    >
      {/* The throbber takes the leading icon's place rather than sitting beside it: a
          control that grew a glyph while working would shift its own label, and the
          leading icon is exactly the slot whose job is "what this button is about". */}
      <Show when={!local.pending} fallback={!local.pendingLabel && <Frames />}>
        <Show when={local.leading}>
          <Icon
            name={local.leading!}
            size={local.iconSize ?? iconSize[local.size ?? "md"]}
            stroke={local.iconSize ? 24 / local.iconSize : undefined}
          />
        </Show>
      </Show>
      <Show
        when={local.pending && local.pendingLabel}
        fallback={local.children}
      >
        {(label) => <Ellipsis>{label()}</Ellipsis>}
      </Show>
      <Show when={local.trailing}>
        <Icon
          name={local.trailing!}
          size={local.iconSize ?? iconSize[local.size ?? "md"]}
          stroke={local.iconSize ? 24 / local.iconSize : undefined}
        />
      </Show>
    </Dynamic>
  );
}
