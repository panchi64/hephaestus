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
  /** Toggled state of a `ghost` button: brightness alone carries it. Pair with
   *  `aria-pressed`. No effect on other variants. */
  active?: boolean;
  /** An action this button started is still running: shows the throbber and disables
   *  the control, so a second press can't duplicate a write. */
  pending?: boolean;
  /** The label while `pending` ("Unlocking"), without an ellipsis: the stepped
   *  ellipsis replaces the throbber as the working indicator. */
  pendingLabel?: string;
  /** Why the button is off, as a sentence: a tooltip and screen-reader description while
   *  `disabled` (the button stays focusable). Ignored while enabled or `pending`. */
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

/* `primary` draws attention by luminance alone, so it carries no accent halo (§1.3, §5).
   Other variants have no fill, and a hairline only where the edge is the affordance. */
const variantClass: Record<ButtonVariant, string> = {
  primary: "bg-bright text-bg hover:opacity-90",
  default: "border border-line text-text hover:bg-raised hover:text-bright",
  ghost: "text-dim hover:bg-raised hover:text-bright",
  danger:
    "border border-alert/40 text-alert hover:bg-raised hover:border-alert",
};

// Swapped in whole, so `text-bright` and `text-dim` never fight over cascade order.
const GHOST_ACTIVE_CLASS = "bg-raised text-bright hover:text-bright";

/* The type family lives here, not in the shared base: two `font-*` utilities on one
   node resolve by stylesheet order, not by which was meant. */
const sizeClass: Record<ButtonSize, string> = {
  sm: "h-6 px-2 gap-1 text-label font-mono font-medium",
  md: "h-8 px-3 gap-2 text-label font-mono font-medium",
  lg: "h-10 px-4 gap-2 text-body font-mono font-medium",
};

const iconSize: Record<ButtonSize, number> = {
  sm: 12,
  md: 12,
  lg: 16,
};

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
  // `disabled` is omitted from `rest`, which is spread after these attributes and would
  // otherwise overwrite the one `pending` derives, re-enabling the control mid-action.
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
      data-primary={variant() === "primary" ? "" : undefined}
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
      {/* The throbber takes the leading icon's place, so the label doesn't shift. */}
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
