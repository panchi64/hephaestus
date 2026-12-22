import { Show, createUniqueId, omit } from "solid-js";
import { Dynamic, type JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Icon, type IconProps } from "../primitives/Icon";
import { Ellipsis } from "./Ellipsis";
import { Frames } from "./Frames";
import { safeHref } from "./markdownLinks";
import { AnchoredTip } from "./Tooltip";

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
  /** Why the button is off, as a sentence. While `disabled`, it shows as a tooltip and
   *  describes the button to a screen reader, and the button stays focusable so both can
   *  be reached. Ignored while enabled or `pending`. */
  disabledReason?: string;
}

/** Takes a press on a button that looks off but, unlike a natively disabled one, still
 *  receives it. */
const swallow = (e: Event): void => {
  e.preventDefault();
  e.stopPropagation();
};

/** The reason, hidden from the button's own name but readable through
 *  `aria-describedby`, and shown as a tip on the button it sits in. */
function DisabledReason(props: { id: string; reason: string }): JSX.Element {
  let ref: HTMLSpanElement | undefined;
  return (
    <>
      <span ref={ref} id={props.id} hidden>
        {props.reason}
      </span>
      <AnchoredTip anchor={() => ref?.parentElement} label={props.reason} />
    </>
  );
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
  const rest = omit(
    props,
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
    "disabledReason",
    "onClick",
    "class",
    "children",
  );
  const variant = () => props.variant ?? "default";
  const reasonId = createUniqueId();
  // Pulled out of `rest` on purpose: `rest` is spread *after* these attributes, so a
  // `disabled` left in it would overwrite the one `pending` derives — with `undefined`,
  // re-enabling the control mid-action.
  const disabled = () => props.pending || props.disabled || undefined;
  const reason = () =>
    props.disabled && !props.pending ? props.disabledReason : undefined;
  /** Off, but not natively: an anchor has no `disabled`, and a natively disabled button
   *  gets no hover or focus to show its reason on. */
  const inert = () => Boolean(disabled() && (href() || reason()));
  // An outbound address may come from data, so it clears the answer links' scheme
  // allowlist or the control is no link at all. An in-app path is the caller's own.
  const href = () =>
    props.external ? (safeHref(props.href) ?? undefined) : props.href;
  return (
    <Dynamic
      component={href() ? "a" : "button"}
      href={href()}
      target={href() && props.external ? "_blank" : undefined}
      rel={href() && props.external ? "noreferrer noopener" : undefined}
      type={href() ? undefined : (props.type ?? "button")}
      disabled={inert() ? undefined : disabled()}
      aria-disabled={inert() ? "true" : undefined}
      aria-describedby={reason() ? reasonId : undefined}
      aria-busy={props.pending ? "true" : undefined}
      onClick={inert() ? swallow : props.onClick}
      class={cx(
        "inline-flex items-center justify-center whitespace-nowrap transition-colors",
        "disabled:cursor-not-allowed disabled:opacity-40",
        "aria-disabled:cursor-not-allowed aria-disabled:opacity-40",
        props.active && variant() === "ghost"
          ? GHOST_ACTIVE_CLASS
          : variantClass[variant()],
        sizeClass[props.size ?? "md"],
        props.block && "w-full",
        props.class,
      )}
      {...rest}
    >
      {/* The throbber takes the leading icon's place rather than sitting beside it: a
          control that grew a glyph while working would shift its own label, and the
          leading icon is exactly the slot whose job is "what this button is about". */}
      <Show when={!props.pending} fallback={!props.pendingLabel && <Frames />}>
        <Show when={props.leading}>
          <Icon
            name={props.leading!}
            size={props.iconSize ?? iconSize[props.size ?? "md"]}
            stroke={props.iconSize ? 24 / props.iconSize : undefined}
          />
        </Show>
      </Show>
      <Show
        when={props.pending && props.pendingLabel}
        fallback={props.children}
      >
        {(label) => <Ellipsis>{label()}</Ellipsis>}
      </Show>
      <Show when={props.trailing}>
        <Icon
          name={props.trailing!}
          size={props.iconSize ?? iconSize[props.size ?? "md"]}
          stroke={props.iconSize ? 24 / props.iconSize : undefined}
        />
      </Show>
      <Show when={reason()}>
        {(text) => <DisabledReason id={reasonId} reason={text()} />}
      </Show>
    </Dynamic>
  );
}
