import { omit } from "solid-js";
import { Dynamic, type JSX, type ValidComponent } from "@solidjs/web";
import { cx } from "../cx";

export type TextVariant =
  | "title"
  | "label"
  | "micro"
  | "plate"
  | "meta"
  | "code"
  | "caption"
  | "name"
  | "body"
  | "reading"
  | "readout"
  | "readout-lg"
  | "display";

export type TextTone =
  /** Punctuation and other glyphs that carry no words (a `·` separator). */
  | "mark"
  | "dim"
  | "default"
  | "bright"
  | "accent"
  | "nominal"
  | "warn"
  | "alert"
  | "info"
  | "queue"
  /** The ground colour, for text set ON a filled accent — the action tier's
   *  band. Never on the page's own ground, where it is invisible. */
  | "inverse";

/* The only place the type scale and its two voices (§2) are written. Mono is the console:
   its controls, legends, states and values, which change in hard cuts. Sans is for reading:
   sentences, and content a person or a model wrote. */
const variantClass: Record<TextVariant, string> = {
  title:
    "text-title font-mono font-bold uppercase tracking-label transition-none",
  label: "text-label font-mono font-medium transition-none",
  micro: "text-micro font-mono transition-none",
  // `plate` names a region and `meta` reports a state; the tracking tells them apart.
  plate:
    "text-plate font-mono font-medium uppercase tracking-plate transition-none",
  meta: "text-meta font-mono font-medium uppercase tracking-label transition-none",
  code: "text-code font-mono transition-none",
  // Any sentence at fine-print size: a hint, a description, a reason.
  caption: "text-caption font-sans",
  // What a person or a model called something: a sender, an event, a subject.
  name: "text-label font-sans font-medium",
  body: "text-body font-sans",
  // The one step of the reading scale: thread content that isn't markdown.
  reading: "text-prose font-sans",
  readout: "text-readout font-sans font-medium",
  "readout-lg": "text-readout-lg font-sans font-medium",
  display: "text-display font-sans font-semibold tracking-tight",
};

const toneClass: Record<TextTone, string> = {
  mark: "text-mark",
  dim: "text-dim",
  default: "text-text",
  bright: "text-bright",
  accent: "text-accent",
  nominal: "text-nominal",
  warn: "text-warn",
  queue: "text-queue",
  alert: "text-alert",
  info: "text-info",
  inverse: "text-bg",
};

/** Element attributes pass through to the rendered element — an `id`, a `ref`, a
 *  scroll handler, an inline `style` for a size the caller computes (a viewer's zoom
 *  step). Colour and type still come from `variant`/`tone`. */
export interface TextProps extends Omit<
  JSX.HTMLAttributes<HTMLElement>,
  "children" | "class"
> {
  variant?: TextVariant;
  tone?: TextTone;
  /** Element to render. Defaults to <span>. */
  as?: ValidComponent;
  /** One line, ending in an ellipsis when the parent is too narrow for it. */
  truncate?: boolean;
  class?: string;
  children: JSX.Element;
}

/** Typographic primitive — the type-scale authority for the whole system. */
export function Text(props: TextProps): JSX.Element {
  const rest = omit(
    props,
    "variant",
    "tone",
    "as",
    "truncate",
    "class",
    "children",
  );
  return (
    <Dynamic
      component={props.as ?? "span"}
      class={cx(
        variantClass[props.variant ?? "body"],
        toneClass[props.tone ?? "default"],
        props.truncate && "min-w-0 truncate",
        props.class,
      )}
      {...rest}
    >
      {props.children}
    </Dynamic>
  );
}
