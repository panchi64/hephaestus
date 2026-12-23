import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  createUniqueId,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon } from "../primitives/Icon";
import { cursorStep } from "./listCursor";
import { Popover } from "./Popover";
import { STATUS_CELL_ACTION_CLASS, STATUS_CELL_CLASS } from "./StatusBar";

export interface SelectOption {
  value: string;
  label: string;
  /** What a `cell` trigger reads in the narrowest composer, where the label has no room. */
  short?: string;
  /** A dim line under the label, in the menu only — the trigger stays one line. */
  description?: string;
  /** A background class (`bg-warn`, …) for a small square before the label, on the
   *  trigger and in the menu, for options that carry a colour of their own. */
  swatch?: string;
}

function Swatch(props: { class: string }): JSX.Element {
  return <span aria-hidden="true" class={cx("size-2 shrink-0", props.class)} />;
}

export interface SelectProps {
  /** Uppercase field label rendered above the control. */
  label?: string;
  options: SelectOption[];
  value?: string;
  /** Value-based change handler (consistent with Checkbox/Toggle), so callers
   *  can pass a string setter directly: `onChange={setModel}`. */
  onChange?: (value: string) => void;
  invalid?: boolean;
  /** Dim helper or error text below the control. */
  hint?: string;
  disabled?: boolean;
  /** Trigger text when no option matches the current value. */
  placeholder?: string;
  /** `sm` is the inline-strip trigger — 24px and label-sized, for a row of settings
   *  under something that matters more (the composer's controls). Default `md`. */
  size?: "sm" | "md";
  /** Render the trigger as a `StatusBar` cell, for a picker inside a status bar.
   *  Overrides `size`, and the menu becomes the ruled, numbered one. */
  cell?: boolean;
  /** Layout glue (width/height/margins) merged onto the field wrapper. */
  class?: string;
  "aria-label"?: string;
}

/** Dropdown select with a frontend-rendered menu, so it matches the design system rather
 *  than the OS control. */
export function Select(props: SelectProps): JSX.Element {
  const selected = createMemo(() =>
    props.options.find((o) => o.value === props.value),
  );
  const selectedLabel = () => selected()?.label;
  const triggerLabel = () => selectedLabel() ?? props.placeholder ?? "Select…";

  // Focus stays on the trigger, since the panel is portalled to the body; the trigger names
  // the active row through `aria-activedescendant`.
  const baseId = createUniqueId();
  const optionId = (i: number) => `${baseId}-opt-${i}`;
  const [active, setActive] = createSignal(-1);
  const selectedIndex = () =>
    props.options.findIndex((o) => o.value === props.value);

  // Keep the active row in view as the arrows walk a list longer than the panel.
  createEffect(
    () => active(),
    (i) => {
      if (i >= 0)
        document
          .getElementById(optionId(i))
          ?.scrollIntoView({ block: "nearest" });
    },
  );

  const onTriggerKey = (
    e: KeyboardEvent,
    open: boolean,
    setOpen: (open: boolean) => void,
  ) => {
    const openKey =
      e.key === "Enter" ||
      e.key === " " ||
      e.key === "ArrowDown" ||
      e.key === "ArrowUp";
    if (!open) {
      if (!openKey) return;
      // Prevented so the button's own Enter/Space click doesn't toggle it straight
      // back shut.
      e.preventDefault();
      setActive(selectedIndex() >= 0 ? selectedIndex() : 0);
      setOpen(true);
      return;
    }
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      const opt = props.options[active()];
      if (opt) props.onChange?.(opt.value);
      setOpen(false);
      return;
    }
    if (e.key === "Tab") {
      setOpen(false);
      return;
    }
    // A cell's menu prints each row's number; the number picks it.
    const digit = props.cell ? Number.parseInt(e.key, 10) : Number.NaN;
    if (digit >= 1 && digit <= Math.min(9, props.options.length)) {
      e.preventDefault();
      props.onChange?.(props.options[digit - 1]!.value);
      setOpen(false);
      return;
    }
    const next = cursorStep(e.key, active(), props.options.length);
    if (next === null) return;
    e.preventDefault();
    setActive(next);
  };

  return (
    <div class={cx("flex flex-col gap-1", props.class)}>
      <Show when={props.label}>
        <Text variant="label" tone="dim">
          {props.label}
        </Text>
      </Show>
      <Popover
        block
        // Described rows run two to three lines, hence the taller cap.
        variant={props.cell ? "console" : "default"}
        panelClass={cx(
          "overflow-y-auto",
          props.cell ? "w-72" : "py-1",
          props.options.some((o) => o.description)
            ? "max-h-[28rem]"
            : "max-h-72",
        )}
        trigger={({ open, setOpen }) => (
          <button
            type="button"
            disabled={props.disabled}
            aria-label={props["aria-label"] ?? props.label}
            aria-haspopup="listbox"
            aria-expanded={open() ? "true" : "false"}
            aria-invalid={props.invalid ? "true" : undefined}
            aria-activedescendant={
              open() && active() >= 0 ? optionId(active()) : undefined
            }
            onClick={() => {
              if (!open()) setActive(selectedIndex());
              setOpen(!open());
            }}
            onKeyDown={(e) => onTriggerKey(e, open(), setOpen)}
            // Space activates a button on key*up*, after the keydown above has already
            // picked or opened; letting it through would toggle the panel again.
            onKeyUp={(e) => {
              if (e.key === " ") e.preventDefault();
            }}
            class={
              props.cell
                ? cx(
                    STATUS_CELL_CLASS,
                    STATUS_CELL_ACTION_CLASS,
                    "w-full text-left text-text outline-none",
                  )
                : cx(
                    // Like Input: filled, and only `invalid` draws a border.
                    "flex w-full items-center border bg-raised text-left outline-none transition-colors disabled:cursor-not-allowed disabled:opacity-40",
                    props.size === "sm" ? "h-6 gap-1.5 px-2" : "h-8 gap-2 px-3",
                    props.invalid ? "border-alert" : "border-transparent",
                  )
            }
          >
            <Show when={selected()?.swatch}>
              {(swatch) => <Swatch class={swatch()} />}
            </Show>
            {/* A cell takes the bar's own type, not a `Text` variant. */}
            <Show
              when={!props.cell}
              fallback={
                <>
                  <span
                    class={cx(
                      "min-w-0 flex-1 truncate",
                      selected()?.short &&
                        "@max-composer-narrow/composer:hidden",
                    )}
                  >
                    {triggerLabel()}
                  </span>
                  <Show when={selected()?.short}>
                    {(short) => (
                      <span class="hidden min-w-0 flex-1 truncate @max-composer-narrow/composer:block">
                        {short()}
                      </span>
                    )}
                  </Show>
                </>
              }
            >
              <Text
                variant="label"
                tone={selectedLabel() ? "bright" : "dim"}
                class="min-w-0 flex-1 truncate"
              >
                {triggerLabel()}
              </Text>
            </Show>
            <Icon
              name="chevron-down"
              size={props.cell ? 10 : 12}
              class={cx("shrink-0", !props.cell && "text-mark")}
            />
          </button>
        )}
        panel={({ close }) => {
          const pick = (value: string) => {
            props.onChange?.(value);
            close();
          };
          return (
            <div role="listbox" aria-label={props["aria-label"]}>
              {/* A cell's menu names itself in a plate, since the cell that opened it
                  shows only the value. */}
              <Show when={props.cell && props["aria-label"]}>
                {(label) => (
                  <div class="border-b border-line px-2.5 py-2">
                    <Text variant="plate" tone="dim">
                      {label()}
                    </Text>
                  </div>
                )}
              </Show>
              <For each={props.options}>
                {(opt, i) =>
                  props.cell ? (
                    <button
                      type="button"
                      id={optionId(i())}
                      role="option"
                      tabindex={-1}
                      aria-selected={
                        opt.value === props.value ? "true" : "false"
                      }
                      onClick={() => pick(opt.value)}
                      onMouseEnter={() => setActive(i())}
                      class={cx(
                        "grid w-full grid-cols-[8px_minmax(0,1fr)_auto] items-center gap-x-2.5 gap-y-0.5 border-b border-line px-2.5 py-2 text-left last:border-b-0 hover:bg-raised",
                        (opt.value === props.value || i() === active()) &&
                          "bg-raised",
                        opt.value === props.value && "heph-selected-edge",
                      )}
                    >
                      <Swatch class={opt.swatch ?? "bg-mark"} />
                      <Text
                        variant="label"
                        tone={opt.value === props.value ? "bright" : "default"}
                        class="whitespace-nowrap"
                      >
                        {opt.label}
                      </Text>
                      <Text variant="meta" tone="dim">
                        {i() < 9 ? String(i() + 1) : ""}
                      </Text>
                      <Show when={opt.description}>
                        <span class="col-start-2 col-end-4 font-sans text-label text-dim">
                          {opt.description}
                        </span>
                      </Show>
                    </button>
                  ) : (
                    <button
                      type="button"
                      id={optionId(i())}
                      role="option"
                      tabindex={-1}
                      aria-selected={
                        opt.value === props.value ? "true" : "false"
                      }
                      onClick={() => pick(opt.value)}
                      onMouseEnter={() => setActive(i())}
                      class={cx(
                        "flex w-full flex-col gap-0.5 px-2 py-1.5 text-left transition-colors hover:bg-raised",
                        (opt.value === props.value || i() === active()) &&
                          "bg-raised",
                        opt.value === props.value && "heph-selected-edge",
                      )}
                    >
                      <span class="flex items-center gap-2">
                        <Icon
                          name="check"
                          size={12}
                          class={cx(
                            "shrink-0",
                            opt.value === props.value
                              ? "text-nominal"
                              : "opacity-0",
                          )}
                        />
                        <Show when={opt.swatch}>
                          {(swatch) => <Swatch class={swatch()} />}
                        </Show>
                        {/* No `truncate`: the panel grows to fit its longest label. */}
                        <Text
                          variant="label"
                          tone={
                            opt.value === props.value ? "bright" : "default"
                          }
                          class="whitespace-nowrap"
                        >
                          {opt.label}
                        </Text>
                      </span>
                      {/* Capped so a long description wraps instead of widening the panel. */}
                      <Show when={opt.description}>
                        <span
                          class={cx(
                            "max-w-60 font-sans text-caption text-dim",
                            opt.swatch ? "pl-9" : "pl-5",
                          )}
                        >
                          {opt.description}
                        </span>
                      </Show>
                    </button>
                  )
                }
              </For>
            </div>
          );
        }}
      />
      <Show when={props.hint}>
        <Text variant="caption" tone={props.invalid ? "alert" : "dim"}>
          {props.hint}
        </Text>
      </Show>
    </div>
  );
}
