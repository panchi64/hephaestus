# Hephaestus Design System — **Instrument**

*A computer terminal an engineer works at on a space station: mono controls and readouts on ruled, square panels, pure-neutral surfaces, and Helvetica for whatever there is to read.*

**Version 1.4** · Status: Foundation spec · Supersedes *Terminal-HUD 0.1*

**The test for every element: would it be on that console because it does a job?** A panel legend, a status lamp, a live figure, a ruled panel and a hard-cut change of state all do. A repeated heading, a decorative serial number, a count of zero, a scanline and a glow don't.

*1.1 adds the mission-control register: a console group, a caution & warning grid, a mission clock, the `plate` type step, and §11.1's ambient field — a dithered planet behind every page.*

*1.2 settles the chat surfaces on that register — **the square console**: ruled frames, bare contents, mono plates, square corners, no resting shadow. A soft-card register (rounded fills, sans labels, soft elevation) was weighed against it and rejected. It adds the **action tier** (§10.18), the one loud frame for anything the run is waiting on the operator for, and removes the LED edge light, the composer's ambient bloom and the ⌘K palette.*

*1.3 names the console and gives it the whole mono voice: controls, titles and field labels join the machine's values, and sans is for reading (§2). Every column starts with one 48px strip (§10.3), panels are banded (§10.2), settings share one row (§10.2b), and the station bar (§10.13b) runs across the foot of the window. The planet keeps to quiet screens (§11.1). It retires the tile, the console group as a separate component, the page IDs, and stats strips outside Health.*

*1.4 adds the signals (§10.21): a diff bar, a tick strip, a braille pattern for each kind of work and a braille progress bar, where a small graphic says what a number or a sentence did.*

---

## 0. Reading this document

This is a foundation spec, not a component catalogue. It defines the *rules* and the *tokens* — the atomic decisions everything else inherits from. Someone should be able to open an empty CSS file and reproduce the look from the values below without guessing.

Two surface modes are defined throughout: **Ink** (dark, default) and **Paper** (light). They share structure, grid, type, and motion — only color and elevation differ. Build a component once; it works in both by swapping the token set.

If this document and the code disagree, this document is wrong and should be fixed. It leads the implementation in `frontend/src/ui/theme/`, and nowhere else declares a raw value.

### What changed from Terminal-HUD 0.1, and why

The previous system was a faithful terminal/FUI pastiche: everything monospaced, everything uppercase, every corner square, no shadows, no easing. It was distinctive and it was *loud* — the density that made a cockpit readout legible made a 19-surface workspace feel like clutter, because every element shouted at the same volume and nothing could recede.

Instrument keeps the skeleton and changes the voice:

| | Terminal-HUD 0.1 | Instrument 1.0 |
|---|---|---|
| Type | Mono everywhere | **Mono for the console, sans for reading** (§2) |
| Labels | `UPPERCASE` + tracking, always | Sentence case; uppercase for titles, legends and states |
| Color | Green-tinted near-blacks, off-whites | **Pure `#000` / pure `#FFF`**, true neutral grays |
| Accent | Phosphor green, both modes | Green in Ink, **instrument blue in Paper** — and rationed harder |
| Elevation | Forbidden (no shadows) | **Shadow only on what floats** (§6) |
| Corners | Square, always | **Square, everywhere** (1.2 console register; the 3px/6px radii of 1.0 are retired) |
| Borders | "Free ink" — everywhere | **The exception** (§7); space and surface value separate first |
| Motion | Hard-cut steps only | **Two registers** — eased for the interface, instant for the machine (§8) |

What deliberately survived, because it was the good part: the 4px grid, the hairline data grid, tabular figures, semantic-only color, registration marks, and diegetic microcopy.

---

## 1. Design principles

1. **Volume is hierarchy.** The old system's failure was that everything was equally loud. Most of the interface should sit at a *low* volume — recessive, neutral, unhurried — so the one thing that matters can be the only thing that is bright, elevated, or colored. If two things on a screen are both shouting, one of them is wrong.
2. **Two voices, never blurred.** The console is mono; what there is to read is sans. This is a semantic distinction, not a decorative one (§2).
3. **Precision without density theater.** Numbers align, fields don't reflow, state is always visible rather than implied. But density is no longer a goal in itself — whitespace is a legitimate tool, and an empty region is not wasted ink.
4. **Semantic color only.** The resting palette is pure neutral. Color appears to *mean* something — nominal, warning, alert, info, queued — or to mark the single element holding primary focus. A screen with nothing happening is grayscale.
5. **Systematic, not bespoke.** Spacing, naming, iconography, and microcopy follow consistent rules, so a screen the operator has never seen still reads as familiar.
6. **Flight hardware, not science fiction.** The identity comes from things that work: banded panels, square lamps, one ruled line across the top, a station bar, mono controls, hard-cut machine motion. Every one passes the job test at the head of this document. No scanlines, no glow, no invented telemetry.

---

## 2. The two voices

**This is the central idea of the system.** Everything else is in service of it.

### Mono — the console

`JetBrains Mono`. What is engraved on the console, and what it reports: page and dialog titles, navigation, buttons, tabs, menus, field labels, setting names, panel legends, states, figures, times, model names, file paths, code.

Mono is set at 11–13px, always tabular, and it **never animates smoothly** (§8): a console changes in hard cuts. Capitals are for titles, legends and states; controls and labels are in sentence case.

### Sans — what there is to read

`Helvetica Neue`. Sentences, and anything a person or a model wrote: descriptions, help, errors, empty-state explanations, Talos's answers, the home greeting, message text, an event's title, an email's sender, a thread's name in the rail.

Sans is calm, sentence-cased and generously spaced, and it animates smoothly (§8).

### The test

> Is it read, or is it operated and scanned?

Read → sans. Operated or scanned → mono. "Compact at" names a control: mono. "How full the context gets before that happens" is a sentence: sans.

A thread's name is content, so the rail sets it in sans. At the head of the open thread it is the page's title, and takes the title's mono capitals like every other page.

```
┌──────────────────────────────────────────┐
│  CONTEXT                          ← mono │
├──────────────────────────────────────────┤
│  Compact at              [ 80 ] %  Save  │  ← mono
│  How full the context gets        ← sans │
│  before that happens.                    │
└──────────────────────────────────────────┘
```

*Checks: `tooling/lint/voice.ts` rejects a sentence in a mono `Text`; `bans.ts` rejects type classes set by hand outside `ui/`.*

---

## 3. Grid & spacing

### Base unit

**4px.** All spacing, sizing, and positioning are multiples of 4. This is unchanged and non-negotiable — it is what makes the layout feel engineered rather than arranged.

### Spacing scale

| Token | px | Typical use |
|---|---|---|
| `space-1` | 4 | Label-to-value gaps, intra-control padding |
| `space-2` | 8 | Padding inside dense cells, icon-to-text |
| `space-3` | 12 | Control padding, group separation |
| `space-4` | 16 | Panel padding (default) |
| `space-5` | 20 | Panel padding, roomy |
| `space-6` | 24 | Section separation |
| `space-8` | 32 | Major region separation |

Flush is the absence of spacing and needs no token. (`space-0` and `space-12` were declared and never used, and are gone.)

### Density

Instrument runs at **one step less dense** than Terminal-HUD. Where the old system reached for `space-1`/`space-2` inside a panel, reach for `space-2`/`space-3`. Where a page used `space-4` between sections, use `space-6`.

The exception is **tabular data** — tables, log output, list rows, `dense` panels (§10.14) and ledgers like the launchpad's activity list. Density is a virtue there because scanning many rows is the task. Keep those at `space-1`/`space-2` vertical. Prose, a form or a stack of cards is read one at a time and doesn't take it.

### Margins & gutters

- **Gutters:** `space-4` default; `space-2` inside dense tabular regions.
- **Viewport margins:** `space-6` minimum, `space-8` on wide layouts.
- **Reading measure:** prose caps at ~72ch. Nothing forces the operator to track a line across a 2560px display.

---

## 4. Typography

### Typefaces

| Role | Stack | Notes |
|---|---|---|
| **Sans** | `"Helvetica Neue", Helvetica, Arial, system-ui, sans-serif` | The interface voice. Not self-hosted — Helvetica Neue is not licensable for web serving, and it is present on the target machine. Arial/Liberation are metric-compatible enough that the fallback degrades gracefully rather than reflowing. |
| **Mono** | `"JetBrains Mono", ui-monospace, SFMono-Regular, monospace` | The machine voice. Self-hosted woff2, subset (see `fonts.css`), including Braille Patterns for throbbers. |
| **Display** | *= Sans* | There is no separate display face. Oswald is retired: a heavy condensed grotesque was the loudest thing on any screen it appeared on, which §1.1 forbids. Display size is Helvetica at 40px with negative tracking. |

### Two scales: chrome and reading

There are **two anchors**, and keeping them apart is the point.

The **interface scale** (`--type-*`) dresses chrome — rails, labels, readouts,
tables, controls — and stays dense at a 13px body, macOS system-text density.
That is the right register for an instrument panel you *scan*.

The **reading scale** (`--prose-*`) dresses rendered markdown and nothing else —
assistant messages, research reports, documents — and is anchored on 16px/1.5,
the browser default and the size long-form reading is standardized around.

One scale cannot serve both. Pushing chrome up to 16px bloats a nineteen-row rail
into something you scroll; holding prose at 13px asks the operator to read a
five-paragraph answer at rail-label size. The surfaces differ in *how they are
looked at*, so they differ in scale.

#### Interface scale

| Token | Size/LH | Family | Weight | Case | Use |
|---|---|---|---|---|---|
| `title` | 16 / 24 | Mono | 700 | UPPER, +0.08em | The one title of a page, an open thread, a dialog or a drawer |
| `label` | 12 / 16 | Mono | 500 | Sentence | Controls, field labels, setting names, column heads, header values |
| `micro` | 11 / 16 | Mono | 400 | as-is | Machine values: times, counts, paths, model names |
| `plate` | 10 / 14 | Mono | 500 | UPPER, +0.16em | **Engraved legend.** Names a region: a panel's band, a ledger, a header readout |
| `meta` | 11 / 16 | Mono | 500 | UPPER, +0.08em | A state: `RUNNING`, `DRAFT`, `NOMINAL` |
| `caption` | 11 / 16 | Sans | 400 | Sentence | A sentence at fine-print size: hints, descriptions, an empty state's explanation, a form error |
| `name` | 12 / 16 | Sans | 500 | as-is | What a person or a model called something: a sender, an event, a memory |
| `code` | 12 / 16 | Mono | 400 | as-is | Code, diffs, patches inside chrome |
| `body` | 13 / 20 | Sans | 400 | Sentence | Default interface text |
| `readout` | 20 / 28 | Sans | 500 | Sentence | Primary values, panel figures |
| `readout-lg` | 32 / 40 | Sans | 500 | Sentence | Hero value — one per screen, tabular figures |
| `display` | 40 / 44 | Sans | 600 | Sentence | The wordmark on sign-in and the splash, −0.02em tracking |

#### Reading scale (`.heph-prose` only)

| Token | Size/LH | Family | Weight | Use |
|---|---|---|---|---|
| `prose-code` | 14 / 24 | Mono | 400 | Inline and fenced code |
| `prose` | 16 / 24 | Sans | 400 | Paragraphs — 1.5, the WCAG 1.4.12 reading floor |
| `prose-h4` | 16 / 24 | Sans | 600 | `h4`; `h5`/`h6` share it at `text` rather than `text-bright` |
| `prose-h3` | 20 / 28 | Sans | 600 | `h3` |
| `prose-h2` | 24 / 32 | Sans | 600 | `h2`, −0.02em tracking |
| `prose-h1` | 28 / 36 | Sans | 600 | `h1`, −0.02em tracking |

**Four heading levels need four steps.** Rendered markdown used to put `h3` *and*
`h4` at body size, so a heading was separated from its own paragraph by weight
alone — which in a long assistant answer reads as a bolded sentence, not as
structure. `h5`/`h6` are in the ladder too, because markdown emits them and an
unstyled `h6` falls to the browser default of ~10.7px in the one place the
operator does not write the source.

**Prose code runs one step under the sans beside it.** JetBrains Mono's x-height
is large enough that a size-matched inline `code` reads as *bigger* than the
sentence around it; 14/16 is the ~0.875em every prose stylesheet on the web
converges on. Its line-height stays on the prose 24px so an inline span never
opens up the line it sits in.

**`Markdown dense` (`.heph-prose-dense`) steps headings down one rung** (`h1` at
`prose-h2`, `h2` at `prose-h3`, `h3` at `prose-h4`) and leaves body text at the
reading size. It is for prose read inside a narrow pane, where full-size headings
outshout the pane's own name; the reading floor is not negotiable, so only the
headings give.

**Never reach for `--type-*` inside `.heph-prose`, or `--prose-*` outside it.**
That is precisely what re-couples the two scales, and the next time one moves the
other follows silently.

#### Reading rhythm, and the second place it is written

Blocks sit 16px apart; a heading takes more above it and less below (`space-8` for
`h1`, `space-6` for `h2`/`h3`, `space-5` below that, `space-2` after any of them),
so a section opens on space and binds to the paragraph it introduces.

**That cascade is transcribed a second time in `Markdown.tsx`, and the copy is load-
bearing.** The `streamStable` path wraps each top-level block in its own `div`, so
those wrappers — not the `<p>`/`<h*>` elements — are what `.heph-prose`'s child
selectors match, and every heading-aware rule misses them. `blockSpacingClass` exists
to restate the same ladder in spacing utilities. When the two disagree the symptom is
nearly invisible: an answer is set to one rhythm while it streams and to another once
it reloads from history. Change one side, change the other.

#### The reading register has its own colour

`.heph-prose` takes `--text-reading`, not `--text`. The argument is the same one the
reading *scale* makes, carried into colour: a value tuned for a rail row is not a
value for five paragraphs.

**The two modes step differently, and the asymmetry is the point.** Ink moves a long
way — 8.3:1 to 13.9:1 — because light-on-dark is where the difference bites. Thin
strokes on black bleed into the ground, and a grey that reads as crisp on a one-line
label reads as haze over a screenful. Paper moves barely at all, to 12.5:1, because
halation is a property of light on dark and dark-on-light has none: 10.9:1 is
already comfortable for long-form, and driving it toward black would make a
screenful harsher rather than easier.

This leaves every other dim surface alone, which is what it is for. The deliberate
subtlety of reasoning, rails and metadata lives in `--text-dim` and the `micro`/
`meta` voices; none of it was ever wired through the prose colour, so raising the
reading register costs the ambiance nothing.

### Rules

- **Controls and labels are sentence case.** "Compact at", not "COMPACT AT".
- **Capitals belong to `title`, `plate` and `meta` only**, and the variant sets them. Write the text in sentence case.
- **`plate` names a region; `meta` reports a state.** One is the legend engraved on a panel, the other the value the panel is currently showing. They are deliberately one step apart in size and twice apart in tracking (+0.16em against +0.08em), because a legend that measures the same as its own readout stops reading as a legend. A third uppercase-mono step is only worth its keep while that holds: if `plate` ever starts appearing where a value should be, delete it and use `meta`.
- **Display type takes negative tracking** (−0.02em), as do prose `h1`/`h2`. Helvetica at those sizes set at 0 looks loose; this is the single most recognizable Swiss-modernist tell.
- **Tabular figures for anything that changes or aligns.** Set globally; never turn it off in a table or a counter.
- **Left-align, ragged right.** No justification. Centering only for an isolated hero readout.
- Hierarchy is **size → weight → brightness**, in that order. Reach for color last, and usually not at all.
- **A control's height is derived from its type, not chosen.** Line-height plus the padding the size is meant to read as (`Button` sm 24 / md 32 / lg 40 over the interface scale). If a step ever moves, its control heights move with it — a box sized against the old scale clips the new text.

---

## 5. Color

The base is pure neutral. Both modes are built on true black and true white — no green tint, no warm paper, no off-white. The old tints read as a *theme*; pure neutrals read as a *material*.

### 5.1 Ink (dark — default)

| Token | Hex | Use |
|---|---|---|
| `bg` | `#000000` | App background — pure black |
| `surface` | `#0A0A0A` | Panels, cards |
| `surface-raised` | `#161616` | Hover, selected, nested surfaces |
| `surface-sunken` | `#0F0F0F` | A fill *set into* the page, not lifted off it — one speaker's turn in a transcript. Nowhere below black to go, so it steps up. **Matched to Paper perceptually, not by hex delta:** the same raw step off `#000` carries far less perceived lightness than off `#FFF`, so a mirrored value read visibly fainter than its Paper twin. ΔL\* ≈ 4.3 from `bg`, against Paper's ≈ 4.2 |
| `surface-stripe` | `#0A0A0A` | Every other row of a striped list (§10.7), over `bg`. Fainter than `surface-sunken`, which marks a change of speaker |
| `surface-selected` | `#1F1F1F` | The open row of a striped list (§10.7). Quiet text on it is `text`, not `text-dim` |
| `line` | `#212121` | Hairline borders (the default rule) |
| `line-strong` | `#333333` | Emphasized borders, active control outlines |
| `text-dim` | `#858585` | Quiet text that is still read: telemetry, hints, inactive labels (5.7:1 on `bg`, 4.9:1 on `surface-raised`) |
| `mark-dim` | `#6E6E6E` | Non-text marks only: icons, glyph squares, separators, diagram edges (4.1:1 on `bg`, 3.6:1 on `surface-raised`). Never letters or digits |
| `text` | `#A8A8A8` | Default text (8.3:1) |
| `text-bright` | `#FFFFFF` | Primary values, active state — pure white |

| Accent | Hex | Meaning |
|---|---|---|
| `accent` | `#34D67F` | **Signature / primary focus.** Phosphor green, retuned off the CRT glow |
| `accent-nominal` | `#34D67F` | Active, healthy, OK |
| `accent-warn` | `#F2A93B` | Caution, degraded |
| `accent-alert` | `#FF5C5C` | Error, critical, destructive |
| `accent-info` | `#5AA2FF` | Live data, secondary signal |
| `accent-queue` | `#B48CFF` | Waiting in line for capacity — a run that has not started |
| `accent-command` | `#2E68FF` | A slash command that will run, or did: a solid fill under white text (§10.12) |

### 5.2 Paper (light)

| Token | Hex | Use |
|---|---|---|
| `bg` | `#FFFFFF` | App background — pure white |
| `surface` | `#FFFFFF` | Panels sit *level* with the page; a hairline and a shadow separate them, not a fill (§6) |
| `surface-raised` | `#F5F5F4` | Hover, selected, nested surfaces |
| `surface-sunken` | `#F4F3F0` | **The one place Paper cannot hold "panels sit level with the page."** A transcript alternates two voices and tells them apart by fill; with `surface` = `bg` = white, that distinction vanishes. So it steps *down* — but only to a tint. Push it further (`#F0EFEC` was tried) and it crosses into a visible panel behind every operator turn, which is the thing this must not become |
| `surface-stripe` | `#F9F9F7` | Every other row of a striped list (§10.7), over `bg` |
| `surface-selected` | `#E9E9E5` | The open row of a striped list (§10.7). Quiet text on it is `text` |
| `line` | `#E4E4E1` | Hairline borders |
| `line-strong` | `#CFCFCB` | Emphasized borders |
| `text-dim` | `#6B6B67` | Quiet text that is still read (5.4:1 on `bg`, 4.8:1 on `surface-sunken`) |
| `mark-dim` | `#8A8A85` | Non-text marks only (3.5:1 on `bg`, 3.1:1 on `surface-sunken`) |
| `text` | `#3D3D3A` | Default text (10.9:1) |
| `text-bright` | `#000000` | Primary values — pure black |

| Accent | Hex | Meaning |
|---|---|---|
| `accent` | `#0B3D91` | **Signature / primary focus.** Deep instrument blue (10.0:1 on white) |
| `accent-nominal` | `#0E7A46` | Active, healthy, OK |
| `accent-warn` | `#9A6510` | Caution, degraded |
| `accent-alert` | `#C0342B` | Error, critical, destructive |
| `accent-info` | `#0F5FA8` | Live data, secondary signal |
| `accent-queue` | `#6A3FB5` | Waiting in line for capacity — a run that has not started |
| `accent-command` | `#0B3D91` | A slash command that will run, or did: a solid fill under white text (§10.12) |

> **The signature accent is mode-dependent and that is intentional.** Phosphor green is the product's lineage and it belongs on black — it is also, literally, what a mission-control console displayed, which is why Ink keeps it. On white it turns acidic and illegible, so Paper carries the same idea executed for a light substrate: a deep instrument blue, cool and precise. `accent-nominal` stays green in both modes because green *means* "OK" independently of the theme.
>
> Paper's blue was `#0077B6` (cerulean, 4.9:1). It moved to `#0B3D91` — the darker, less saturated blue of a printed standards manual, which reads as ink on a plate rather than as a web link, and clears the §12 floor twice over at 10.0:1. **Only the signature moved.** `accent-alert` stays `#C0342B`: the brighter red of the same lineage (`#FC3D21`) measures 3.6:1 on white and fails §12 outright, and a semantic token is not worth re-pointing for a hue that cannot be read.

> **These hexes are defaults, not constants.** The operator can set any of them, per theme, from Settings → Appearance (`ui/theme/accent-overrides.ts`, which overrides the raw `--accent*` custom properties through one scoped stylesheet — so every utility and the action tier's band and tint follow without knowing the feature exists).
>
> **What that does and does not relax.** The *set* of accents is closed and the meaning of each is fixed — rules 1–5 below are untouched, because they govern the token, not the hue. An operator choosing a different red for `accent-alert` has restyled "error"; they have not made `accent-alert` available for decoration.
>
> **§12's 4.5:1 floor stops being a guarantee and becomes a warning.** The shipped values are tuned to pass and a test asserts they still do (`ui/theme/contrast.test.ts`), but a chosen value is the operator's call: the editor reports the ratio and says when it is below the floor, and then honours it. Blocking would be the wrong trade — it is their interface, and a contrast ratio is information, not a permission.

### Usage rules

1. **A screen at rest is grayscale.** If nothing is running, failing, or awaiting the operator, no hue appears. A slash command is the exception: its highlight (`accent-command`) stays on the sent message, as the record that it invoked something.
2. **One meaning per accent, system-wide.** `accent-warn` is never a brand color, a chart series, or a highlight.
3. **Brightness separates active from inactive**, not hue (`text-bright` vs `text` vs `text-dim`).
4. **At most two accents visible in a region.** Three reads as decoration.
5. **`accent` marks primary focus, and there is at most one per screen** — the primary action, the live run, the awaiting-approval card. It is never a glow (§6).6. **A count is never coloured unless it counts faults.** "6 published" and "4 embedded" are bright, not green; "2 alerts" is red only while it is above zero. An accent is not a palette either: a calendar tells its calendars apart by a mark's shape, not by borrowing `nominal` or `info`.

---

## 6. Elevation & shadow

Terminal-HUD banned shadows outright. Instrument uses them, sparingly, and for one purpose: **saying what is on top.** Never for mood, never for a card that is merely present.

**Shadows are for things that float over content** — menus, popovers, tooltips, toasts, modals, drawers. Nothing that sits in the flow of a page carries one: not the composer, not a transcript row, not the action tier (§10.18). The composer is separated from the transcript by its opaque `surface` fill and its `line-strong` frame, and the transcript fades out above it (§10.17). `Panel` carries none either: it is a `surface` fill inside a 1px `line` rule, and a state recolours the rule (`active` → `info`, `alert` → `alert`) rather than glowing.

The two modes model elevation differently, because they physically must:

- **Paper elevates with shadow.** Surfaces are pure white and level with the background, so a hairline plus a soft shadow is the only thing that lifts them.
- **Ink elevates with surface value.** A black shadow on a black background is invisible. Depth in Ink comes from `surface` → `surface-raised` and the hairline; shadow is added only for true overlays, where it darkens the content beneath.

| Token | Ink | Paper | Use |
|---|---|---|---|
| `shadow-1` | `0 0 0 1px white@5%, 0 1px 2px rgba(0,0,0,.60)` | `0 0 0 1px black@7%, 0 1px 2px rgba(0,0,0,.05), 0 1px 1px rgba(0,0,0,.04)` | Small floating things: popovers, tooltips, toasts |
| `shadow-2` | `0 0 0 1px white@7%, 0 8px 32px rgba(0,0,0,.80)` | `0 0 0 1px black@8%, 0 12px 32px -8px rgba(0,0,0,.16), 0 2px 6px rgba(0,0,0,.06)` | Overlays: modals, drawers, menus, lightbox |
| `shadow-focus` | soft white halo, `0 0 8px 1px @22%` + `0 0 22px 5px @11%` | same shape, dark | **Keyboard focus.** A halo, never an outline |

### No zero-blur layers, anywhere

**A shadow layer with no blur is a border.** `0 0 0 1px <color>` does not read as light coming off an element; it reads as an outline drawn around it. `shadow-focus`, the one attention shadow, is built from blurred layers only.

The single exception is the **1px hairline ring** carried inside `shadow-1`/`shadow-2` at 5–8% opacity. That is not an attention signal; it is the surface's edge definition, folded into the shadow so it costs no layout (§7). In Paper it is load-bearing: a white card on a white page has no other edge.

### Attention is drawn by luminance and mass, not glow

Hierarchy comes from brightness, and hue is reserved for meaning (§1.3, §5). The **primary button carries no halo**: an inverted bright slab is already the brightest thing in its region, and that is the whole signal.

**The composer has no glow.** It used to wear a wide neutral aura (`shadow-bloom`) on the launchpad and a lit strip along its top edge in a conversation (§10.9, removed). Both were light standing in for structure, and the console register has the structure: an opaque fill, a `line-strong` frame. Light that reaches 90px past an edge lands on the last thing the model said.

**Things waiting on the operator get mass, not light** — the action tier's filled band, tinted body and filled primary (§10.18).

### Rules

1. **Keyboard focus is a neutral halo, never an outline** — and **text-entry fields get nothing at all.** `input` and `textarea` announce focus with a blinking caret, an unambiguous native indicator no other control has; a shadow on top of it is decoration around the thing the operator is already looking at. Everything else (button, link, select, summary, anything tabbable) keeps the halo, and it must stay *visible*: a focused button has no caret, and a keyboard user who cannot see where they are is the accessibility failure this rule exists to prevent. **The one exception is a row inside a ruled list** (the action tier's answer rows, its action cells): a halo there is clipped by the neighbouring rows, so they take a 2px outline in the frame's tone instead.
2. **Shadows are for floating things only** — menus, popovers, tooltips, toasts, modals, drawers. Nothing in the flow takes one; the composer and the action tier included.
3. **No shadow on a data grid.** Tables and list rows sit flat. Shadows separate *layers*, and rows are not layers.
4. **Shadows never replace a surface's hairline.** Every elevated surface keeps the ring folded into its shadow so it stays defined against any backdrop.

---

## 7. Corners & borders

Corners are **square.** The 1.0 system rounded controls to 3px and containers to 6px; the console register (1.2) resolved that contradiction in favour of the machined edge, and the two radius tokens are gone. Nothing takes a radius: buttons, inputs, chips, checkboxes, tabs, menus, panels, modals, popovers, toasts, rows, cells, state marks (square, not round dots) and count badges. Square is the absence of a radius, so it has no token. Outside icon glyphs (§9) and the work log's socket outlines (§8), the one curve left in the product is the scrollbar thumb.

Every scroll container takes the `scrollbar-thin` utility (`ui/theme/styles/utilities.css`): a 6px bar, a `--line-strong` thumb that turns `--mark-dim` on hover, and a transparent track. A scroller without it shows the platform's default bar.

**Selection and hover are fills, not shapes.** Hover is the `surface-raised` fill and nothing else — no outline box, no radius, no accent. A selected row is `surface-raised` plus a 2px bright inset edge on its leading side (a tab: under it); a selected segmented cell is inverted. The edge is an inset shadow, so it costs no layout.

### Borders — the exception, not the default

Terminal-HUD called the hairline "free ink" and used it everywhere. It is not free. A border is a line the eye must resolve, and a screen of bordered panels inside a bordered layout beside a bordered rail is the specific thing that made the old interface feel cluttered: **every region announced its own edge, whether or not anything needed dividing there.**

The order of preference for separating two things:

1. **Space.** If a gap says "these are different", that is the whole job. Most separation is this.
2. **Surface value.** A panel one step lighter than the page is an object without being a box.
3. **The shadow's own ring.** `shadow-1` and `shadow-2` carry a 1px hairline ring as part of the shadow, so an elevated surface stays defined without a border in layout — this is what lets modals and toasts drop their borders and still read as distinct. A popover is the exception, below.
4. **A real border — last.** Only where a line does work nothing else can.

**A border is justified when:**

- it is a cell edge in a **ruled data grid** — a table, a bank of settings, a genuinely tabular list, where the rule aligns values across rows and is doing structural work;
- it is a **control's own edge**, where the border *is* the affordance (a secondary button, a text field's resting state);
- it is a **process timeline** rail, where an unbroken vertical line is the thing being communicated;
- it is the **boundary between two tiled panes** — a splitter, or a strip stacked on the region below it. Panes fill one surface edge to edge, so there is no gap for space to work in, and anything inside a framed region is bare (§8), so there is no fill for surface value to work with. Both of the other devices are unavailable by construction, which is exactly the case this last resort is for. The splitter's own hairline is that line; it does not draw a second one;
- it is a **panel** (§10.2): the frame, and the hairline under its band. The console is built of ruled panels, and the band is where each says what it is;
- it is the **strip** at the head of every column (§10.3). Its rules meet as one line across the window;
- it is a **popover** or a menu, in `line-strong`. It opens over undimmed rows that share its near-black fill in Ink, and the shadow's ring is lost among them.

**A border is not justified** around a panel inside a panel, under every list row, or around a chip. All of those were borders drawn where the eye had already found the break. A tag (§10.5) is outlined because side by side its words have no other break, and a fill there outweighs the subject line above it.

- **Hairline (1px, `line`)** for the justified cases above.
- **`line-strong`** marks an emphasized or hovered edge.
- **There are no 2px borders.** One shifts layout by a pixel on a change of state. Selection is `surface-raised`, `text-bright` and the 2px inset edge above; `shadow-focus` is keyboard focus only.

---

## 8. Motion — the two registers

Motion follows the two voices (§2), and this is the most distinctive rule in the system.

### Human register — sans surfaces

Anything the interface does on the operator's behalf moves **smoothly**: panels, menus, drawers, modals, toasts, hovers, focus rings, disclosure, tab changes, color transitions on sans elements.

```
--motion-fast:  120ms
--motion-base:  180ms
--ease:         cubic-bezier(0.2, 0, 0, 1)   /* decelerate */
```

Short, decelerating, never bouncing. The feel is *refined and settled* — a well-damped mechanism, not a spring. Nothing exceeds 240ms; nothing overshoots.

### Machine register — mono elements

Anything rendered in mono changes **instantly**. No transition, no fade, no interpolation.

```
--motion-machine: 0ms
--ease-machine:   steps(1, end)
```

A token counter ticking, a run state flipping `QUEUED` → `RUNNING`, a latency figure updating, a log line appending, a hash resolving — these snap. The operator should feel the computer acting at machine speed while the interface around it moves at human speed.

**This contrast is the effect.** A mono value that eases into place reads as decoration and undercuts the premise; a sans panel that hard-cuts reads as broken. Match the register to the voice.

### The reveal — how anything in the human voice arrives

One motion, one component (`Reveal`), used for everything the interface puts on screen on the operator's behalf: an overlay opening, a panel revealing, a turn landing in the transcript, a run of answer text arriving.

**It is a blur fade.** Content resolves out of a blur as it fades, and with `rise`, settles the last few pixels into place while it does — so it reads as *materializing into position* rather than as a light being turned up on something that was already sitting there. That distinction is most of the refinement; opacity alone is the generic version of this.

Three parameters, no variants: `distance` (0 for a fade, 4px for an overlay settling, 10px for a turn arriving — beyond that the movement starts reading as decoration), `duration` (180ms default, 240ms ceiling), and `blur` (3px default; `0` opts a very large surface out, where blurring the whole raster costs more than the effect returns).

Two things it deliberately does not do. **It never exits** — an exit animation delays the operator getting what they asked for. **It does not replay on update** — the animation fires on mount, so a streaming block does not re-animate on every delta.

**It must never reach the machine's voice.** The per-character reveal in the answer skips code, samples, **tables** and math outright: a code block or a data grid landing hard *inside* an answer that eases in around it is the two registers visible in a single paragraph, and blurring it in would erase the one contrast the transcript is built on.

A table earns that exclusion three times over — its header band is already mono because a column header names a machine field, its cells are values a process emitted rather than sentences a person wrote (§2), and a grid is read in two dimensions, so a reveal sweeping left-to-right through cells reads as flicker rather than as arrival.

### The construction reveal — how a region the operator opens arrives

`Reveal` says *content materialized here*. Some regions want to say *a place was
made, and then filled*, and that is a different sentence: a region the operator
deliberately opened should read as having been built for them, not as having been
there all along with the light turned up.

So a **construction reveal** draws its own frame before it fills. A single `+` at
the origin corner splits; one half travels the top edge with a hairline drawn
between them; both drop down the sides as the sides close; and the glass surface
resolves inside the frame that has just been described. Closing runs the gesture
in reverse, so the region is taken apart rather than switched off.

Seven surfaces use it, and the list is meant to stay short: the chat **View**,
the **settings dialog**, the **park dock** (the approval/question dock that takes
the composer's slot), the **404** plate, the **unlock plates** (login and setup, and
the Private area's PIN prompt, which is the same plate on a `FramedOverlay`),
the **first-run walkthrough's column**
(a place prepared for the operator before the workspace exists), and the composer's
**context breakdown** (behind the context bar, through `RevealPopover`). It is the
arrival of a place, so it belongs to things that are places. A menu, a toast, a confirm and a form
dialog all keep the ordinary reveal — being *built* would be theatre at that
size, and the gesture stops meaning anything if everything performs it.

The context breakdown is the one that looks like a popover, and what puts it on the
list is what it's *for*, not its size. The operator opens it to read at their own
pace, what the context window is full of and which of those answers calls for which
action, and points at it while they do. That is a place they went to.
A menu is the opposite act: a choice made on the way to something else, dismissed
the moment it's made. So the composer's level picker and model picker, which share
the bar with the context gauge, stay menus. Two things side by side arriving differently is the
distinction doing its job, not an inconsistency.

It runs at the **stage budget (320ms)**, which is not a new exception to the
ceiling below: the ceiling governs what the operator is waiting on, and a whole
region arriving or leaving already has that budget. Its phases overlap; strictly
sequential beats inside 320ms read as a stutter rather than as one continuous
gesture. The content inside is **one fade, never a per-child stagger**.

The frame is **inset**, not flush to the region's edge. Flush, it lands a hairline
away from whatever edge was already there, and two rules a few pixels apart read
as a mistake rather than as a frame. Where a neighbour's edge collides, the fix
belongs to the neighbour — a splitter beside a self-framing panel hides its own
rule until reached for.

**The frosted surface is the framed region itself**, never a card wrapped around
it. Give the fill a radius and an elevation and it becomes a second container:
the frosted area then reads as a pane the marks are decorating rather than as the
pane the marks describe. Anything inside a framed region is therefore bare — one
glass layer, at the frame's own box.

And be honest about what the blur buys. Over a flat ground it does nothing,
because blurring a uniform field returns that field; translucency and the value
shift are what make it read as a material. It pays where something is genuinely
behind it — an overlay over the transcript, a dialog over a working page.

### Permitted animations

- Eased (human): the reveal above, hover and focus transitions, height on disclosure, ambient state colour (240ms).
- **The trace-in** (`.heph-trace-*`) — a row arriving on a trunk. The construction reveal's sentence at the size of one line: the elbow hanging the row off its parent draws itself down and then across (overlapping, so it reads as one L), and the row resolves out of the ordinary blur-fade as the stroke reaches it. The stroke arrives **charged**: the elbow, its length of trunk and the socket's outline around the row's glyph land in the info tone and cool to their own colour over 240ms, and one band of light crosses the row's text from the socket outward — every segment clips the same band, so it reads as one sweep across the row, not one per segment. No phase runs past 240ms, the whole gesture is over by ~420ms, and nothing waits on it. The row's label speaks `meta` at the dim tone, so it recedes under what the row is about. The socket and the label are the work log's voice (§10.12b): the log is drawn as a schematic — one trunk, an elbow into each row's socket, the model's remarks between the rows, a script's calls branching off the script's own socket, the chevron at the row's far end. The socket's **outline says what kind of thing the row is**: a square for a tool call (work, a building block), a diamond for context read into the model (an opened skill, a recalled memory, the plan read back), a circle for reasoning, and a square pointing right for a brief or message sent to a sub-agent — pointing left on the report that comes back. Every outline shares one centre and the glyph is 12px in all of them, so the glyphs stand in one column. A row the chassis put there rather than the model (injected context) hangs off a **dashed** elbow into a dashed outline, which is what tells the two apart now that no row has a card to refuse; and the running row's length of trunk and its elbow turn `info`. **It plays on arrival and nowhere else.** A row traces in when its id is new to the trunk: a work log's row that a streaming run just added, and an agent thread the latest read of the thread list put under its parent in the rail. A row that only moves is not an arrival and stays still, as does everything on a thread opening, a log opening, or a list re-read that added nothing. Lighting a row that had merely moved is what put the glow on the previous call instead of the new one.
- **The fold** (`foldMotion.ts`) — rows of the work lane becoming bars in the stack beside them (§10.12b). A hairline draws itself around the rows, the box compacts and slides to its place while the rows below glide up, and it becomes the bars, which land bright and cool. The beats overlap and are over in 300ms, on the stage budget, since nothing waits on them. It changes paint only: the lane, the bars and the message are in their final places from the first frame. One box moves at a time, and a new fold cuts the last one short. It plays when a running turn folds rows and when that turn ends, and not when a thread opens, the operator opens or closes the lane, the pane is resized, the tab is hidden or motion is reduced. *Check: `workLane.smoke.test.ts`.*
- Stepped (machine): caret blink, the work patterns (§10.21), the braille throbber (`⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏`) as a "working now" indicator where one character fits, the loading ellipsis (no dots to three, 400ms a step, read off the page clock so every label ticks on one beat and a pending button's dots carry into the splash; still in a hidden tab, a static `…` under reduced motion), live-state pulse, the action tier's waiting square (`steps(2)`, 1.2s; static under reduced motion, §10.18), value tick-over, **the reasoning wall** (§10.10).

The chat transcript is where the two registers are visible at once, and it is the reference implementation: the mono reasoning wall lands hard, the sans answer beneath it eases in token by token.

### Forbidden

Bouncing, springs, overshoot, staggered cascades, eased *decorative* spinners, parallax, anything over 240ms, and any animation that runs while the operator is not looking at it. The ambient field's turning clouds (§11.1) are the one exception to the last: they are stepped, stop on a hidden tab, and hold still under reduced motion.

**One stated exception to the 240ms ceiling: the answer's per-character reveal (320ms).** The ceiling governs anything the operator is *waiting on* — a control answering a click, an overlay opening — where a long duration reads as lag. Nothing waits on this one: it is paced to a stream that already takes seconds, and a character is legible well before it finishes settling. Under the ceiling the resolve is over before the eye reaches it. If a second case ever wants this exemption, it has to clear the same bar — nothing is waiting.

**And the reveal's stagger is paced to the arrival rate, not fixed.** A fixed per-character step cannot serve both ends of the range: fast enough for 300 characters a second and it is invisible at 30; slow enough to see at 30 and each run is still resolving when the next three have landed, which puts later characters ahead of earlier ones and scrambles the order outright. Each run is instead spread over roughly the measured gap until the next one, so the reveal front travels at whatever speed the model is producing and looks the same at any of them. A burst too large to stagger inside that gap resolves its overflow together, which bounds how far the reveal can trail the text — the caret sits at the true end, and a reveal that lagged would strand it ahead of anything visible.

**One stated exception to the ban on staggered cascades: the rail's thread list arriving.** The threads appear one after another, top to bottom, as if the console were reading them out. A heading's words cut on and its hairline draws across; then each row's square cuts on bright and drops to its own colour (machine), its title resolves out of the blur fade as it settles (human), and its readout cuts on last. A list is the one place where order is itself the information, and nothing waits on this one. The limits are what make it allowed:

- 24ms between rows, and the last row in view starts within `--motion-stage` (320ms) however many there are, so a long list tightens its step. Rows below the fold start with the last one in view.
- It plays once for each thread: when the list first appears, when the Private area opens (that section alone), when a thread comes back from the lock, and for a new thread, alone. A re-read of the list, a reorder, a search, a project switched back to, a page change and a lock play nothing.
- It changes paint only. Every row holds its place and takes clicks and keys from the first frame.
- It plays nothing on a hidden tab or under reduced motion.

`playSequence` (`ui/sequence.ts`) paces it and `features/chat/railArrivals.ts` decides what is arriving. No other list does this: a second one would make it decoration.

### Reduced motion

`prefers-reduced-motion: reduce` collapses the human register to 0ms. The machine register is already 0ms, so it is unaffected — the throbber is the one exception and is retained as a functional live indicator. A work pattern holds one of its frames, since its words already say that work is going on.

---

## 9. Iconography

- **Stroke-based, 1.5px visual weight**, geometric, never friendly or filled. Two source grids (16px bespoke, 24px Iconoir) are normalized to a uniform stroke by the `Icon` primitive, which also supplies round caps and joins.
- **Corners are smoothed, not square.** A rect-based glyph carries `rx="1"` on the 16px grid so it matches the rounded joins of the Iconoir set. Glyphs are the one exception to §7's square corners. Hard corners survive only where the shape *is* a hard corner — a registration mark, a crosshair.
- **Every glyph fills ~75% of its box.** That is where the Iconoir set sits; a bespoke glyph drawn edge-to-edge reads a full size step larger than its neighbours even though both render at 16px. Optical size, not nominal size, is what the eye compares.
- **Colour comes from `currentColor`**, so an icon takes the tone of the text beside it and re-colours with the theme. Never hardcode a fill or stroke colour.
- **The glyph names the action, not the metaphor everyone else uses.** A paper plane for send and an upload tray for attach are the two most generic marks in messaging UI — the exact look this system is trying not to have, and both were also the busiest shapes in the set at 16px. Send is a **departure arrow** (a diagonal, three straight lines); attaching a document is the **`file` body carrying a `plus`**, because attaching is not uploading — `upload`/`download` keep the arrow-and-tray, and they mean the server.
- **A thing has one glyph everywhere.** A side panel tab and the tool rows about the same thing share it, so a row and its tab match: `tasks` (two checked rows), `route` (a plan's joined steps), `agents` (one square branching to two), `terminal`, `diff` (a plus line over a minus line), `artifact` (a framed page), `folder`, `globe`, `browser`.
- **Redraw a pair, or neither.** `upload`/`download` are read as mirrors of each other; changing one alone is how a set starts to drift.
- No emoji, ever.
- **Registration marks are retained** — corner `+` crosshairs, reticles — and they are one of the system's signatures. Use them at `text-dim` and at `micro` scale so they frame without competing.
- **A registration mark must bracket an object, not the window.** They belong on home's plate, the sign-in and 404 plates, and framed overlays, and nowhere else: a page header is a ruled strip (§10.3), not a framed plate. Whatever they bracket needs enough inset (~20px) that the marks never collide with the content.
- Icons inherit `currentColor` and follow the text tone they sit beside.

---

## 10. Components

Anatomy plus tokens. These map directly onto `frontend/src/ui/`.

### 10.1 Field — label + value

The atomic unit. A `label` (`text-dim`) above or beside its value (`text-bright`). An optional `micro` line beneath carries the machine detail.

### 10.2 Panel

`surface` fill, square, inside a 1px `line` rule, no shadow. A named panel starts with its **band**: a 32px `surface-raised` strip over a hairline, holding the `plate` legend at the left and `meta` at the right (a count, a status flag, a small button). A panel with no name has no band. A state recolours the frame (`active` info, `alert` alert). The body is padded 12px; `flush` rows pay the same 12px themselves, so text lines up with the legend.

**One band per box.** A panel never goes inside another panel. What would be the inner one is a row, a rule or a gap.

**A panel is a claim on attention.** Ambient regions, such as the launchpad's activity ledger, sit directly on the page with a legend and no frame.

`Composer`'s `bare` drops the fill and keeps the frame, for a composer inside another surface: a fill on a fill reads as a grey slab, and the `line-strong` frame still says "type here".

**A region whose width the operator controls lays out by container query, not viewport breakpoint.** A resizable pane (the chat's side panel) can be 420px or 1200px on the same screen, so `sm:`/`md:` answer a question about the window that the content never asked. The pane is the container (`@container`, named where its header needs its own query); what sits in it responds with `@md:`/`@3xl:`. Viewport breakpoints stay for the page shell, whose width *is* the window's.

### 10.2a The side panel

**Labelled tabs, one view at a time** (`ViewportTabs`). A tab is glyph, name and figure, always in the same order. Every tab is on screen at every width: the strip never wraps, scrolls or drops one, and says less instead (`viewport/tabLayout.ts`). The unselected tabs lose their names first and name themselves in a tip, then the figures there is no room for. At the narrowest the selected tab is a glyph too, and the bar below names the view. A square on a tab means amber, something in that view needs the operator; red, something failed and its figure has no room; white, something new.

**One bar per view** (`PaneFrame`). Its status or figures are at the left and its controls at the right, wrapping to a second line only when they have to. A view draws no header row of its own.

**One scroller per view** (`SurfaceBody`). The scroller and the column inside it are two elements: a column with a fixed height squeezes its rows and cuts their text before it scrolls. Nothing inside a list scrolls on its own; long content shows its last lines and a "Show all" button. *Check: `panelCrush.smoke.test.ts`.*

**Rows** (`SurfaceCard`, `ChangeFileRow`) open from an arrow at the left. The headline is the thing itself, a command or a page's name, and its state and time drop under it in a narrow pane. A path shows its file name first, and its folder is cut from the start (`PathLabel`).

**Three widths**, by container query: a row fits on one line from `@md` (448px), two columns from `@xl` (576px), and a wide layout from `@4xl` (896px).

**A plan is read as one document** (`PlanSurface`): title, body and numbered steps, all at the reading size in a column of at most 640px. A wide pane adds a list of its sections. It is answered in one place: in the composer's slot, or under the plan where the panel covers the chat.

**A diff keeps the code's own colours** (`DiffView`). A changed line has a tinted row, an edge and a sign, and only the changed words of an edited line are marked. Lines too different to be an edit get the tint alone. A line shows one number. Its old one stands beside it only where the two differ, and not in a narrow pane. It is side by side from 896px. A file's status is a whole word (Added, Renamed), and an ordinary edit goes unnamed in a narrow pane.

**Only the operator changes the width.** One stored width, 480px to start and 420px at least, changed by dragging the edge and reset by double-clicking it or pressing Enter on it. A window too narrow for both squeezes it, down to 320px, without changing the stored width. No view has a width of its own, so nothing moves when a tab is switched.

**A second view only on request.** "Show below" in a tab's menu puts one view under another, with a named header and its own close. The panel never splits itself. When it is too short for two, it draws the one last worked in, the other's tab brings that one up, and the pin returns with the room.

**A view that opens itself takes a closed panel, never an open one.** A plan to approve, the first View and a browser the agent started open the panel when it is shut. When it is open, the tab is marked and the view being read stays.

**The header has one panel button.** Beside it stand signals that open the tab they are about, each present only while it is true: `3 sub-agents`, `1 needs you`, `Plan to review`, `2 new`.

### 10.2b Settings rows

A settings pane is `SettingList`s of `SettingRow`s: a panel ruled like a bank of switches. A row has its name and one or two sentences at the left, its control at the right; the text gives way, never the control, which drops below the text only when there is no room beside it. A longer explanation goes behind the ⓘ beside the name. What differs from normal follows the name; a warning goes under the row.

- A number saves with its own Save, in the default style, enabled once the field differs (`NumberSetting`).
- A switch and the figure it governs are two rows, and the figure is off while the switch is.
- A form that adds something sits in its own panel under the list it adds to.

### 10.3 Strips and headers

**Every column starts with one strip**, `--strip-h` (48px) tall with its rule included: the rail's name row, the page header, the open thread's title, the side panel's tabs, and in the settings dialog the search row and the section's title. Their rules meet as one line across the window. A strip carries `data-strip`. *Check: the page walk, at 900 and 1440px.*

**The page header** (`Page`) is one line: the `title`, its **readouts**, then a state, with buttons at the right. No subtitle, serial number or marks. On a phone the title and buttons keep the first line and the readouts drop below it.

**A readout** is a `plate` legend and a bright value: `UNREAD 6`. It is there because the page can't show it better below, so a total the list already shows isn't one. A zero is left out.

**One primary button per view**, in the header where there is one, at the default size. An empty state names that button by its label and doesn't draw a second one. *Checks: `bans.ts` for a `size` on a header button; the page walk for two primaries.*

**A stats strip** (`InstrumentBand`) is Health's alone. There the figures are the page's content.

### 10.4 Readout

The hero value: `readout-lg`, sans, `text-bright`, tabular, with a dim sans `label`. One per screen. Its supporting machine detail goes in a `meta` line, not in the readout itself.

### 10.5 Status flag

A square lamp and a `meta` word, no fill, no border. This is machine state, so it snaps between values with no transition. **Every state but idle lights its lamp**; idle has none.

**A row names only what differs from normal.** `DRAFT`, `HIDDEN` and `NOT EMBEDDED` are shown; `PUBLISHED`, `INDEXED` and `EMBEDDED` are not, since a word on every row says nothing about any of them.

**The lamp carries the hue; the label stays dim.** A status flag reports, it does not ask. A whole word in an accent colour reads as a demand for attention wherever it appears, and a screen with a dozen flags then makes a dozen demands — which is how an accent budget (§5.4) gets spent on nothing.

The exception is `warn` and `alert`, which keep the accent on the label too. Those are the two states that genuinely need to interrupt, and a failure the operator can miss is worse than one more colour on the page. That exception is what makes the rule worth having: when only real problems are coloured, a coloured word means something.

**A tag** (`Tag`) is for labels that sit side by side, where unboxed words run together: an email's Urgent, Spam and category. It is a 14px box, 4px of padding at the sides, holding 10px capitals. The outline and the word share one colour: the accent for `alert` and `warn`, `text-dim` for a label that only describes. The inside is transparent. On a selected row the `text-dim` one steps up to `text`, like the row's other quiet text. Descriptive tags at the end of a line of text (`TagList`) take at most half of it; the rest sit behind a `+N` that opens them. Where the operator can take a tag off, as on an open email, it ends in a close glyph (`onRemove`) whose target reaches past the box.

### 10.7 List row

Single line, square, label left (`label`, or `name` for what a person or a model wrote), mono meta right. Hover fills `surface-raised`. Disabled drops to `text-dim` with a lock glyph. Where the name alone doesn't say what a thing does (skills, workflows), its description is a second line in dim `caption`.

**A row of several lines**, such as an email, alternates `bg` and `surface-stripe` so neighbours read apart without a rule between them. The open row is `surface-selected` with the selected edge, since `surface-raised` is too close to a stripe in Paper; hover is the same fill at 65%. An email's labels are tags (§10.5): Urgent and Spam beside the date, where they are read first, and at the end of the preview line the operator's own labels, then its categories. Unread is an 8px `text-bright` square in the leading gutter with the sender and subject in `text-bright`; once read, the square goes and both turn `text-dim`, and the gutter stays so nothing shifts.

#### Ledger row: the Agents roster

A list row that carries several machine figures per entry: one sub-agent per row, inside one ruled frame.

**Rows stay in launch order**, a child under its parent, whatever state each is in. Stopped ones, whether cancelled or cut off by a limit, leave the list for a closed `Stopped (n)` disclosure under it; their children keep their place, a level further out.

- **Name and state:** the state square, `BRAX · auth-helper-finder`, then the state as a word, which moves below the name where the panel is narrow. A child of another sub-agent takes a dim `└` and 12px of indent per level, inside the row, so every row's rules still reach both sides of the frame.
- **Task**: sans `body`, one line, with what the agent is on now under it in `micro` dim (`alert` for a failure).
- **Readout** (56px): the run clock (§10.16), context % in `micro`, and a 2px gauge filled to that percentage, stacked.
- **Stop**, always visible on a live row. Its slot is held on a finished one, so the readouts keep one column.

Row states:

- **Working:** the 1px `info` live edge (§10.9).
- **Needs your approval, Has a question for you:** the action tier's echo (§10.18), a 2px inset edge and a 5% wash in the ask's tone.
- **Waiting for** the agent that launched it: no colour, since it asks nothing of the operator.
- **Stopped:** the row dims.

### 10.7a Sub-agents in the chat

**One name on every surface:** callsign, then job name (`subagentName`). The class shows only in the agent's own view.

**The launch row** (`AgentLaunchRow`) goes on following the agent after the call has returned: square, name, state word and clock, then what it is on. It is always two lines, because the roster is re-read every few seconds and a row that grew would push the text being read. It stays in the chat and never moves into the work log (§10.12b). Once the agent has reported, the row links to the report, which stays where it arrived.

**The composer's plate** counts them, `3 sub-agents running · 1 needs you`, whether or not Talos is running, and opens the Sub-agents tab.

**The state words** are the shared ones (§13), except where the operator is asked for something: `Needs your approval`, `Has a question for you`, and `Waiting for <name>` for one that waits on the agent that launched it.

**The agent's view** (`SubagentDetail`) takes the roster's place in the tab: a header (`SubagentHeader`), then its transcript, brief, tasks, report and changes, each a tab present only when it has content. The header is one line: the way back to the list, the name, then the state word, the clock and the context used, which wrap below the name only where they don't fit beside it. Stop and Open as thread are glyphs at the end of the tab strip. The name opens a menu of the other agents, without the stopped ones. The class and model head the brief, and the roster's counts are left to the list. The message box stays at the foot whichever is open, and says under it that the parent hears only what the agent reports.

Changes are announced to a screen reader when an agent finishes, fails or needs the operator, never on a re-read (`AgentAnnouncer`).

### 10.8 Controls (button, input, select, chip, toggle)

Square, hairline border, `space-2`/`space-3` padding, a mono `label` in sentence case. Focus is `shadow-focus`, always neutral. A **primary** button, one per view, is an inverted bright slab and nothing more.

**On is luminance, not hue.** A checked toggle or checkbox is a `text-bright` edge and knob, the way a selected segmented cell is inverted. A switch reports a setting the operator chose, not a health state, so a page of enabled switches stays grayscale.

### 10.9 Live edge — a coloured rule, not light

*The LED edge light (`LedEdge`, `.heph-led*`) is removed.* It was a hairline with a four-layer directional glow reaching ~90px past it; the console register says the same thing without light.

A region that is running right now says so by **its rule turning `info`**: the running row's length of trunk and its elbow in the work log, the reasoning wall's left edge while it streams, a rail row's leading edge (in its run state's own tone, and only for the states worth marking from across the room — live work, a failure, a limit). The rule is the same 1px in both states, so marking a region shifts nothing, and the colour change is ambient state, so it eases (§8). Nothing glows, nothing spills onto its neighbours, and no scroll container has to keep padding for light to fall into.

### 10.10 Reasoning stream

The clearest expression of the two voices in the product, and the reference for how any "the machine is working" surface should behave.

While the model reasons, its trace is **not a message**, so none of it is in the chat. There it is one live step, `Reasoning`, in the turn's lane, ribbon or strip (§10.12b). Opening the work log shows the trace as it streams:

- **Mono, `micro` size, barely tinted** — `accent` mixed at ~25% into `text-dim`, held at ~30% opacity. It reads as machine texture, not as content, and never competes with the answer.
- **A flat wall, not an effect.** The subtlety lives entirely in the *color*: one uniform value across the whole block. **No gradient and no mask.** A faded edge would make it a decorated panel; this is meant to be a surface — a dense wall of machine text sitting behind the response.
- **Clipped** to its stage, `pointer-events: none`.
- **The stage opens by travelling.** The wall's height is a token (`--reasoning-h`), and the region opens over that distance in `--motion-stage` rather than popping in.
- **Cascading and bottom-anchored**, so new tokens push older lines up and out of frame. The wall stays filled to its top edge with older reasoning, and the newest line sits at the bottom where the eye already is.
- **Fixed-height stage**, so the transcript does not reflow line-by-line while the trace streams.
- **Machine register (§8)** — tokens land hard as they arrive. No easing, no fade-in per token.
- **Nothing sits in the foreground.** No label, no throbber. Text arriving *is* the signal that the model is working — the most direct one available — and the `info` edge beside it already says so. Both a "THINKING" label and a spinner on top were restating what the wall and the rail were already communicating, which is the clutter this system exists to remove.

**The handoff.** When the reasoning ends, the wall **gives way in one frame** and the **collapsed reasoning accordion fades in where it stood**. The wall does not travel closed: a stage shrinking over `--motion-stage` slides the rows beneath it while they are read. The accordion holds the full trace, still mono and dim: available, out of the way.

The live layer is `aria-hidden` (it is texture, and a token-by-token live region would be unusable); a polite live region announces that the model is reasoning, and the settled accordion carries the real content.

### 10.11 The answer stream

The counterpart to §10.10, and the other half of the same idea.

The answer is **the interface speaking**, so it belongs to the human register: **each newly arrived run of text fades in over ~220ms**, eased, while everything already on screen stays put. Only genuinely new characters animate — settled text carries no animation even as the markdown block around it re-renders — and a run whose fade is interrupted by the next delta simply lands at full opacity, so the token at the head of the stream is the one that visibly arrives.

Put the two side by side and the system explains itself without a word being read: **the reasoning wall lands hard because it is mono and the machine is thinking; the answer eases in because it is sans and the interface is replying.**

Markdown structure must survive the stream — blocks that have settled keep their DOM across deltas, so only the trailing block re-parses. A streaming answer that renders as plain text and then pops into formatting when it finishes is not acceptable.

**Links in an answer.** A link is the only element in an answer that is a *place the operator can go*, which is what earns it the one accent the resting palette spends on prose: `--accent-info`, underlined, 2px offset. An outbound link — anything but `mailto:` — carries a dim `↗` immediately after its last word, bound to it by a non-breaking space so it can never wrap alone, and names its base domain in the anchor's `title`. The pair is deliberate and split: **the glyph says the link leaves the workspace; the hover says where it goes.** The glyph is a pseudo-element, so it never animates in with the reveal above and never lands in a copied selection.

**A file in an answer.** A path the model wrote is not a place the operator can go — it is a file on their own machine — so it is not an anchor and does not pretend to be one. It is a button: mono, `--accent-info`, dotted underline, and a click asks the machine the app is running on to open that file in whatever the desktop opens it with. The split is the same one the `↗` makes: **the dotted underline says the click leaves the browser entirely; the hover says which file.** Mono because a path is machine voice (§2), which also keeps it out of the answer's reveal — it lands hard while the prose around it eases in. Which files may be opened is settled by the backend against the operator's own project roots and never in the renderer, because the path came out of a model's prose.

Below the answer, the **Sources row** lists the pages the turn's tools actually retrieved, numbered, as base-domain chips. The two devices answer different questions and both are needed: Sources is *what this turn read*, an inline link is *where this sentence came from*. They use the same domain label so the operator can tell at a glance when they are the same page.

### 10.12 The composer

**One component, one layout, two sizes.** The docked input bar and the home page's hero field are the same unit: `size` changes padding (and the hero keeps its width), and nothing else.

**One ruled unit, square.** A single `line-strong` frame on a `surface` fill, with no radius or shadow, holds top to bottom the **plate**, the **field**, the **attachment chips** (square, mono) and the **strip**. `bare` keeps the frame and drops the fill.

**A `/` or `@` token is one cell**, 2px clear of its text inside a hairline: `surface-raised`, with the sigil and a file's folder dim. Once the name at the head of the message is a command's, its cell turns solid `accent-command` with white text, so the change of colour says that sending will invoke it. A partial or unknown name, and a name on a later line, stay grey. The highlight is padded so no letter touches its edge: 5px and 3px in the composer, inside the space around the word because the text can't move under the caret, and 6px with a 3px margin after it on a sent message. *Check: `commandAccent.smoke.test.ts`.*

**The menu is one line a row**: the glyph its kind has in Settings, the name in a column as wide as the longest one, and what it does in dim `caption`. What to type after it shows on the highlighted row only; a note that another source outranks the name always shows.

**The plate** is a 7px square and one line of mono uppercase, dim at rest: what the thread is doing on the left, one aside on the right. The caller fills both (`headerStart`/`headerEnd`), and `title` is the left's fallback (the hero's `Talos · ready`). In chat the left reads, first match wins:

- `Stopping`;
- `Disconnected` in alert, ahead of the run states, since a detached run's clock would go on ticking over nothing;
- `waiting for <endpoint> · #n` while the run queues for capacity, in the queue tone with a still square;
- while a run streams, `Streaming · step n` (`Retrying` while a failed model request is sent again, `Compacting` for a compaction started by hand), in `info` with the square blinking;
- its live sub-agents;
- its last run's ending in that state's tone when it is not Done (the `runState.ts` table the rail reads);
- `Ready`. The thread's name isn't repeated: the strip above the transcript says it.

When the message waits behind a sub-agent or a routine, a row above the composer names the server and offers `Pause it` and `Keep waiting` (`QueueChoiceDock`). It is a hairline-ruled row and not the action tier, because the message goes through without an answer. `Keep waiting` hides it for that wait; after `Pause it` it says the work is stopping after its current step.

The right holds `N queued` while messages wait in the run (it toggles the inbox dock above the composer), else the run clock while it streams, else a worktree thread's branch. With nothing from the caller it says `Draft saved` while the field holds a draft persisted under `storageKey`, only on a composer that already has a plate, so the first keystroke never grows a line. Queued messages also sit dimmed at the foot of the thread, where they will land: the operator's own as `Queued` bubbles, the rest as `Waiting · …` lines. After the operator's Stop the dock reads `Waiting for you` with Resume.

While the thread waits on the operator and the room isn't holding the ask, the plate is *replaced* by the action tier's strip (`Waiting on you · Jump ↑`, §10.18).

**The strip is for everything about the writing** (`StatusBar variant="recede"`): `surface-sunken`, a hairline, no dividers, dim mono in a 28px row that brightens only on hover or focus-within. At its start, what the message *is*: `+` (attach), the folder key, the model and the permission level (its square is hollow at Plan, filled at Auto and red at Full, the one level that never asks), then effort, agent and project. At its end, the state of the thread: `Tasks 3/5 · active` (only when there are tasks), `Stats`, the **context bar** and the commit keys. `+` is disabled, not hidden, while a message is recalled, so nothing reflows. The pickers open menus (`Popover`). The context bar is a 64×4px track filled to the window fraction, with the figure beside it in the tone of the backend's `level` (the strip's own, then warn, then alert). A 1px warn tick crosses the track where this thread compacts (`usage.fold`, the operator's threshold with the thread's override applied) while auto-compaction is on; with it off or unreported there is no tick. Clicking the gauge opens the context breakdown.

**The strip never overlaps itself.** Its widths are the composer's own, not the window's. Below 864px effort, agent and project go behind `more`. Below 704px the cells shorten: the tasks cell is its count, the context bar its figure, and the keys lose their chords. Below 512px tasks, stats and the folder key go behind `more` too. Below 384px the context figure is hidden while a turn runs, which leaves room for Queue beside Stop & correct. The level never shrinks: the model gives way first, down to nothing. Below 512px the level is its first word, `more` is its icon, and Stop & correct reads Correct.

**A thread's folders sit under the field**, above the attachments, for as long as the thread has them: a square mono chip with the folder glyph, its name and `can edit` or `read only`, the full path on hover. Clicking it opens a menu to change that or remove it; while Talos works, taking access away reads `Stop and …`, because it does. The folder key, or a folder dropped on the composer, first says that Talos works on the real files (with a box to stop saying so), then opens the computer's own chooser. While that is open the row says where it opened and offers `Type a path instead`, for an operator who isn't at that computer. *Check: `addFolder.smoke.test.ts`.*

**The commit keys are the machine's** (`.heph-send`): mono, uppercase, 11px semibold, the chord after the word, outlined and filled only on hover. Send is dim while there is nothing to send and bright once there is. While a run streams it reads `Queue` (the message waits for the run's next step) beside `Stop esc`, which reads `Stop & correct` once the field holds text. Stop is outlined in alert with an alert square: it is the one key with a consequence the operator can't take back. It also joins Send while only the thread's sub-agents are running. While recalling, Send reads `Save`.

**One row at rest, grows with its content.** The field (**transparent, borderless, no focus ring of its own**) rests at a single text row in both sizes. It grows as the operator writes, up to 10 lines or 40% of the viewport, whichever is smaller, then scrolls; this is recomputed on resize, so a short window never loses the keys off its bottom edge.

**Enter is a newline; ⌘↵ (Ctrl↵ elsewhere) sends.** A multi-line field that sends on Enter punishes the operator for writing a paragraph; the commit key carries the chord as its hint, so the rule is on screen rather than remembered. Enter during IME composition is never a send.

**↑ in an empty field recalls; the plate says so.** With a `recall` controller wired (chat, for its queued messages), ArrowUp on an empty field lends the field to the newest recalled message, caret at its end; ↑ at the caret's very start walks older, ↓ at its very end walks newer and steps back out past the newest. Anywhere else the arrows move the caret as always. While recalling, the plate is taken over — never stacked under — by the pen glyph and what is being edited on the left and `⌘↵ save · Esc cancel` on the right; the key reads **Save**, attaching is off, chips and `/`/`@` accents stand down, and the entry is announced in the composer's live region. The operator's own draft is never touched — it is not persisted over and comes back the moment the recall ends. Dim rather than accented: a mode of the input is a state, not a signal (§5).

**The unit is the control.** The field carries no chrome because the frame around it already is the input; a bordered box inside a bordered box is two lines where one object exists.

**The composer is always marked, at rest.** It *is* the operator's point of action, so "start typing" must be the obvious move the moment the screen appears — never gated on focus or hover (§6), because a cue that only arrives once you have committed to typing is telling you something you no longer need. The mark is structure, not light: the opaque `surface` fill, and the `line-strong` frame. Neutral at rest, not accented: luminance, not hue.

**No glow, in either size.** No aura and no lit edge: the frame already separates the input from the thread (§6).

**Docked, it floats.** No rule welded to the bottom edge and no ground of its own — the dock sits below the transcript's scroller, never over it, so the ambient field (§11.1) runs on beside and under the composer, and the transcript's text fades out over its last band (§10.17); the transcript keeps exactly that band as its bottom inset, so the last turn at rest clears the fade. Below the unit, only an 8px margin — the shell gives the chat route its bottom edge flush. **While the approval dock holds the slot**, the strip's thread cells stand on their own under it as a `StatusBar` boxed on all four sides (`edge="box"`), with `Disconnected` as its leading cell, since the plate that says it the rest of the time has gone with the composer.

### 10.12a The chat room's title

The column's strip (§10.3). The thread's name as a `title`, and nothing else on its side — the workspace hint under it for a staged worktree thread, the `Frames` throbber while the backend names it — with the branch chip, surface buttons and session menu at the other end. The model, the thread's age and the run state used to ride an eyebrow above it; the model is a control in the composer's strip, and the state is said in the composer's plate. **The title carries no fill and is laid over the top of the transcript**, whose text is masked out beneath it and fades in over one band below it (§10.17); the transcript's top inset is the title block's measured height plus one band, so the first turn at rest starts clear of both. A thread recap pinned under the title is part of that measured block, so nothing scrolls visibly behind it either.

### 10.12b A turn's work, beside its answer

**The chat holds what the agent says and what the operator has to see.** That is the latest message, the answer, views, answered questions, sub-agent launches, images, platform failures, and host commands until they are done. Every other step is the work log's, and so are the short remarks made between steps. *Check: `blocks.test.ts` (`splitTurn`).*

- **The latest message stays until a newer one replaces it**, so the chat is never empty. While the turn works on after it, it is `text-dim`; as the last message it returns to the reading colour. Only its colour changes.
- **A long or structured message never leaves the chat**, nor does a short one followed only by bookkeeping (a memory saved, the task list updated) before the next message. A model may write its answer and then make one more call.
- **A finished turn that ends on a short message keeps the one before it too**, in `text-dim`: the answer may have come before the last check. The agent is told that its beats fold and that its last message has to hold the answer (`voice.md` §7), so this is the net under that rule.
- **Marks that open onto nothing aren't a control.** When the chat shows every step already, the ribbon and strip are drawn without one.

**The work goes in the margin left of the text, by the room there is** (`workPlacement.ts`), measured from the pane and not the window:

| Room | While it works | Once done | Opened |
|---|---|---|---|
| 270px and up | The lane | The ribbon | The lane, in the margin |
| 64px and up | The ribbon, and the turn's status line | The ribbon | A panel over the chat |
| Less | The strip, and the turn's status line | The strip | In place, above the answer |

- **The lane** (`WorkLane`): 236px, with the ribbon's column on its right from the first row. Remarks in `caption`, a stretch of steps as one `micro` row with its count and its reason, what is going on now in `info`. A stretch opens the panel at its steps.
- **The lane keeps to its message** (`workFold.ts`). It may stand 96px below the message beside it. Past that its oldest rows, each remark with the steps it led to, fold into bars in the ribbon; the newest settled ones and whatever is going on stay written. A step is written or a bar, never both, unless the operator clicks the bars to have every row written out. What has folded stays folded, so rows don't jump back in as an answer grows.
- **The ribbon** (`WorkRibbon`): one 10×4px mark per step, stretches set apart, in the tones of every tick strip: hollow for a failure the turn got past, `alert` for one it ended on. Marks join up before they would stand taller than the text.
- **The strip** (`WorkStrip`): the same marks in a row, with the count.

**The text keeps its place and width** when a turn ends and when its lane, ribbon or panel opens. The status line is under the message for the same reason. *Check: `workLane.smoke.test.ts`, at all three widths.*

### 10.13 The operator’s turn

The operator's own message is **a square block anchored right, shrink-to-fit, capped at 78%** of the column.

**The block.** `surface-raised` fill, square corners, no shadow. Its edge is one **1px `line-strong` border on all four sides** — the console's ordinary ruled cell. A heavier 3px `text-bright` edge on the right was tried and dropped in favour of the plain border: the block's side of the column and its fill already say whose it is. **It carries no speaker label.** A `YOU` tag was tried in the top-right corner and removed: the row it needed left an empty band over every message. A header row appears only when the turn has state to show (queued, held, pinned, a version cycler). The body is `text-bright` at the **same size as an answer** (the reading scale — a larger operator size was tried and rejected), left-aligned, padded 10px / 14px. A message sent with a slash command keeps that token's highlight (§10.12); one that merely starts with a path doesn't.

**Time is a hover reveal, on every turn.** No message prints a timestamp at rest. Hovering or focusing inside a turn shows its written-out time in dim mono: on the operator's block it appears in the margin to the block's left, level with its first line; on an answer, in the control row under it. It is taken out of flow on both, so showing it moves nothing. **An answer's control row (Copy, the turn menu, a pin, a version cycler, the stamp) hangs in the 24px gap below the answer**, half in the turn's own bottom padding and half over the next turn's top padding, which is why a hovered or focused turn is raised above its neighbours. It used to be a 24px row above the answer, which put a question 52px from its own answer and 24px from the one before. With no hover the row is always shown and takes its own line.

**Day dividers.** Where the local day changes between two turns, a plate names the new day (`Today`, `Yesterday`, otherwise the date written out) with a hairline running out from it. A thread's first turn gets one only when it is not from today. The divider is a sibling of the turns, never a wrapper, because the scroll code reads turns as direct children. The reveal is the turn controls' own (`REVEAL_ON_GROUP_HOVER`): on a device with no hover it stays shown rather than vanishing, and the full date also rides in the block's `title`. The operator block's Copy / `···` sit in the margin to the left of its foot, so they never meet the stamp.

Width follows content: a three-word prompt is a three-word bubble. A fixed-width block would leave a short turn floating in the middle of an empty region, which reads as a layout error rather than as a message. The cap is what keeps a long paste from spanning the full measure.

Alignment of the *block* and alignment of the *words* are separate decisions: the block sits right (that is what marks it as the operator's), the text inside is left-aligned, because right-ragged prose with any internal structure reads as broken.

**It is rendered, not printed.** The turn goes through `Markdown` — `.heph-prose`, the reading scale, the answer's own colour — so a prompt carrying a list, a fence or a `>` quote is set the way the answer beside it is. Printing the operator's source beside the model's rendered prose read as the product taking one speaker less seriously than the other. The block's edge and tag are what mark the turn as theirs; the text takes `text-bright` (the one colour difference from the answer). A long turn clamps with a `ScrollFade variant="clamp"` over its foot and a Show more/less toggle beneath.

**The transcript's chrome runs at the composer's density; its prose does not.** Every row that isn't reading text — a work log's rows, a View chip, a turn's control row — is 24px, the height of the composer's status cells, and a work log's socket takes a 16px-tall box so a schematic row is no taller than a plain one; the outlines wider than that spill into the row's padding. Turns are separated by 24px (12px of padding above and below each), and the parts inside an assistant turn sit 8px apart. The reading scale is untouched by any of it: density is taken out of the furniture around the words, never out of the words.

**Turns glide in.** Every turn — the operator's on send, the assistant's as it opens — fades up 10px over 200ms in the human register. Fast enough to read as a response rather than a reveal, and it fires once on mount, so a streaming turn never re-animates as deltas land. Opening a thread mounts its turns together, so the transcript settles in as one movement rather than a staggered cascade.

One implementation note that is easy to get wrong: the entry animation runs with `animation-fill-mode: both`, and an animated `opacity` outranks a utility class. A turn that is also *dimmed* (above a compaction divider) therefore needs two nodes — one owning the dim, one owning the movement — or the animation silently cancels the dim.

### 10.13a The shell and the rail

**There is no top bar.** Each column starts at the window's top edge with its own strip (§10.3), and what works on every page is in the station bar at the foot (§10.13b).

**The rail collapses** to a 48px strip (its own toggle, or ⌘B): new thread and search, then the threads that are open, live, waiting, failed or unread as their state squares, then every destination as a 32px icon button with its name in a tip to the right (`RailIconButton`). The squares take the same states as a full row, so a wait on the operator still shows from across the room.

**Below 768px the strip is the resting state**, and the open rail lies over the page instead of beside it. There it is an overlay like any other: the page dims, Esc or a click outside closes it, and so does choosing something. The operator's own choice for a wide window is kept apart, and is back when the window widens.

**A thread with nothing said yet** shows what the first message will run with (project, model, permission level) and a few commands that fill the composer, left-aligned on the turns' text edge. It replaces the generic empty state there because every value on it is live.

**Keyboard shortcuts are listed in Settings → Keyboard**, grouped by where they apply, and `?` opens the list. A binding added to a surface needs its row in `lib/shortcuts.ts`. A key without ⌘, Ctrl or Alt never fires while a field has focus or a menu is open, and no page key fires under a dialog unless the dialog holds what it acts on (the rail, open over a narrow page).

### 10.13b The station bar

One 28px strip across the foot of the window (`StationBar`), under the rail and the page. It is what says the station is running.

```
settings  alerts   lock │ ■ 2 RUNNING │ ■ 1 WAITING │ 5 OF 6 NOMINAL │ ■ WEB SEARCH │      WED, DEC 23 · 4:57 PM
```

- **Keys**, as wide as the open rail: settings, the plugin launcher when a plugin has windows, notifications, lock. They are icons alone when the rail is collapsed.
- **Activity.** `IDLE`, or how many threads are running and waiting, counted as the rail marks them, so a locked private thread is in neither. Choosing the waiting cell opens the thread that has waited longest.
- **Health.** §10.15.
- **Clock.** The local date and time, changing with the minute.
- `OFFLINE` in alert takes the place of activity and health while the backend isn't answering. At rest the bar says nothing about the connection, because a status that never changes is not a status.

Everything changes in hard cuts, and at rest the bar is grayscale. It adds no polling: it follows focus, notifications and Home's own read of the same health. Below 1024px the date goes and the faults become one count; on a phone health goes too.

### 10.14 The dense panel

`Panel dense` is the same box at the transcript's density: a 24px band and rows with an 8px gutter. It is for readouts inside a thread or a dock: a compaction, the inbox, a diagram, the walkthrough's probes. The rows are hairline-separated and run edge to edge.

### 10.15 Caution & warning

Capability health is read by looking for what is wrong, so **only what is wrong is drawn.** The station bar carries a count in words, `5 OF 7 NOMINAL`, then the first two degraded capabilities, each a lamp and a name with its reason in a tip, then `+N` for the rest. Choosing one opens the settings section that fixes it. A capability the operator hasn't set up or has switched off reports `off`: it is a choice rather than a fault, so it is left out of the count and isn't listed. When the health can't be read the bar says `HEALTH UNREAD`, never a zero.

**Caution is amber; alert is red, and alerts come first.** The name keeps the accent (§10.5's exception for `warn` and `alert`), and the square repeats it, so the severity is never hue on a word alone (§12): the count says how many, the order says which is worse.

A ruled matrix of one cell per capability (the annunciator grid) carried this before and is retired. A grid of mostly dark cells read as a wall of empty boxes. A grid of mostly lit cells lost the lit/unlit contrast that made it readable. Either way it outweighed the composer on the one screen whose point is the composer (§1.1).

### 10.16 Mission clock

`T+ 004:21:07` — elapsed time since a thing started, fixed-width, zero-padded, every field always present. Mono, `meta` or `plate` depending on where it sits, and squarely in the machine register (§8): it snaps, it never eases, and it never animates between values.

**It is a formatter over a backend timestamp and nothing else.** The frontend is given `created_at`/`started_at` and renders the difference; it does not decide when anything began. A clock is the easiest place in an interface to accidentally invent state, and this one must not.

One is in use: the **run clock** on an in-flight run, from its `started_at`, in the composer's plate. The **session clock** that ran from the conversation's `created_at` beside the chat title was removed — how long ago a thread was opened is not a question the operator reads the room to answer. A clock is diegetic detail under §11 and stays within its budget — one per region, at the region's edge.

### 10.17 Scroll fade

The chat transcript dissolves at both ends rather than being cut at a line: under the title laid over its top, and above the composer docked below it. It is a **mask on the transcript's own scroller**, not an overlay: the text is fully masked under the title, then fades in over one `--scroll-fade-band` (28px), and fades out over the last band above the composer. Nothing is laid over the page, so the ambient field (§11.1) behind the title and the composer is never blurred or tinted. An overlay of backdrop blur and ground tint was the earlier answer, and over a dithered ground it flattened the field into a dark band at both ends, whether or not any text sat under it.

The scroller keeps an inset of exactly one band at each end (plus the title block's measured height at the top), so what rests there at the end of the scroll clears the fade — never more, or the band becomes dead page. The mask makes the scroller a backdrop root: a glass surface inside the transcript frosts only the transcript.

**`ScrollFade`** is the same idea at the scale of one clamped block — the operator's long turn, a compaction section — saying "there is more below" over its foot: a plain 24px gradient from the block's own ground (`ground="bg" | "surface" | "sunken" | "raised"`), inside the block, no blur (`.heph-clamp-fade`). A hand-rolled `bg-gradient-to-t` is the thing it replaces.

### 10.18 The action tier — things that need the operator

A coloured border alone is too quiet for the one moment the run cannot continue without the operator. In the console register anything **waiting on the operator** gets *mass*: `ActionFrame` (`ui/components/ActionFrame.tsx`), with `tone` naming the kind of ask — **`approval`** (warn/amber: a sensitive action is parked), **`question`** (info/blue: the agent asked something), **`alert`** (alert/red: a conflict or stop that needs a decision). Everything else in the transcript stays bare.

**Anatomy.**

- **The band** — a solid plate in the tone's colour, full width, `space-2`/`space-3` padding: the title on the left and an optional `aside` on the right in `meta` mono, uppercase, in the **inverse** tone (`Text tone="inverse"`, the ground colour), then a 6px **blinking square** in the ground colour. The square blinks hard-stepped (`steps(2)`, 1.2s — machine register) and is static under reduced motion. `live={false}` drops it for a settled record of an ask.
- **The body** — the tone's colour mixed into the ground at ~7% (approval, alert) or ~5% (question), inside a 1px border of the tone. Square corners, **no shadow** — it sits in the flow (§6).
- **No padding imposed.** The frame does not pad its body: a question sits flush under the band, an approval pads its own command and reason.
- **`ActionButtons`** — a wrapping row of square cells with **joined borders** (each cell after the first drops its left rule): mono `meta` uppercase, `line-strong` outlines, and **one filled primary** (`text-bright` on the ground — luminance, not hue). A cell may print its key (`kbd`: `↵`, `esc`) after the label at reduced opacity; binding the key is the consumer's.
- Focus inside the tier is a **2px outline in the tone**, not the halo — a halo is clipped by the neighbouring rows (§6 rule 1).

**The echo.** An ask is visible from anywhere, not only where it was raised: the composer's plate is replaced by a strip (`Waiting on you · Jump ↑`), the thread's rail row takes an inset bar and a tag, and the launchpad's activity row says what is asked. Every echo takes **the ask's own tone**: amber for an approval, blue for a question, red for a decision (`ACTION_TONES` in `ActionFrame.tsx`; nothing parks on a decision yet, so the backend's `AwaitingKind` holds only the first two). The backend reports the kind (`awaiting_kind` on runs and conversations), so a thread that isn't open echoes the same tone as one that is.

**A sub-agent's ask** (`AgentAskDock`) is the same dock with the agent's name in the band. It sits above the composer rather than in its place, since the main agent isn't the one waiting; it never takes focus; and the thread's own ask comes first. Several are offered one at a time (`Next · 1 of 2`), and the one shown holds its place when another arrives. It has no `Y`/`N` keys, which work from anywhere on the page: asks replace each other unprompted, and a press meant for one would settle the next. While the agent's own view is on screen the ask is drawn there instead. One that can't be read says so with `Try again`, and still offers Stop and Next.

**The question card** — `ActionFrame tone="question"` around `ChoiceList` (`ui/components/ChoiceList.tsx`), and the shape of **any** multi-choice ask:

- **The frame is the card.** No padding wrapped around the core: the question text sits directly under the band, then the answers.
- **The answers are a `radiogroup` of edge-to-edge ruled rows**, never laid out side by side. Each row: a 22px square **keycap** with its number, the answer in `body` bright, and its **consequence right-aligned on the same line** in a dim `label` (it drops under the answer below 560px).
- **The picked row** is a **filled keycap** in the tone and a row tinted ~16% toward it — not a full inversion, which would outshout the band. Hover tints ~6%.
- **Free text is a real input row** with a **dashed** keycap (solid in the tone while focused). Typing deselects the options, and the button reads **Send answer**.
- **One footer**: the key hints at the left (`1–N pick · ↑↓ move · type to answer freely`, `micro` dim) and a single filled **ANSWER ↵** at the right.
- **Keyboard**: a number key picks its row (1–9), ↑/↓ move the pick with a roving tab stop, Enter submits — from a row or from the free text.
- Presentation only: `value`/`onChange`/`freeText.onInput`/`onSubmit` — it holds no state and decides nothing about what an answer does.

`ParkDock`, `QuestionAnswerCard`, `ConflictCard` and plan approval all move onto it.

### 10.19 Envelope and notice rows

Text that arrives wrapped, which nobody in the thread wrote, is its own row (`EnvelopeRow`) instead of sitting inline in the text around it: fetched or mailed content inside a tool result, attachment text and a routine's previous run beside the operator's turn, a project's instruction file, a chassis reminder.

- **Anatomy** is the context-injection row's: `ProcessRow`, glyph in a dashed diamond, no hover fill, closed at rest, body in dim `micro` mono capped at `max-h-64`.
- **The label is a word in the machine voice**, never only a glyph (§12): `External · <source>`, `Attachment text · <file>`, `Previous run`, `Project instructions · <path>`, `Reminder · N tasks open`, or `Notice · <kind>`.
- **Untrusted bodies** sit behind a hairline under an attribution line ("Quoted from …, not this workspace's own words"), the block a compaction checkpoint uses for tool-derived text (`QuotedBlock`).
- **What an MCP server marks for the user only** follows the call's result as an `External` row whose source says so (`MCP server, for you only`): the model never read it, so the operator is the only one who can act on it.
- A **notice** (`role: "notice"`) is the same row as a thread turn: no bubble, no actions.

### 10.20 The first-run walkthrough

After the operator creates the platform password, a full-screen surface walks them through Connect a model, Pick the chat model, Helper models, Preferences, and Review and enter. The first two are required; the rest can be skipped. It can be reopened from Settings › Models (**Run setup walkthrough**).

- **The rail** (left) is a quiet "Preparation" checklist in the app rail's chrome: `RailFrame`, one `RailRow` per step in the checklist states (`done` in nominal, `current` bright, `pending` hollow and dim), mono readouts at the right (`1 FOUND`, `SET`, `REQUIRED`), and a done count on the plate. Its `StatusBar` footer carries the `03 / 05` index and Lock.
- **The column** (right) is one centered single column, built in once on first mount with the construction reveal (§8).
- **The status block** is a dense panel (§10.14) that lists only probes that ran (the localhost scan, a connection test and its verdict). A step that hasn't run a probe has no block.
- **Talos's briefing** opens each step in two short parts, first person (voice §14): one sentence on what the section is for, which never changes, then one on what Talos found or recommends. It streams in through the answer's own reveal (`AnswerText`), and when the state changes only the second part is spoken again. It carries no label.
- **One question frame**: a live `ActionFrame tone="question"` holding a `ChoiceList` or a form, with Back and Continue in its footer. It is the only loud element on the page. Every option row says what it is and, under it, why you'd pick it; Talos's pick carries `RECOMMENDED` in its consequence column. A step with several settings (the roles, the workspace) gives each one line — its name and purpose at the left, a `Select` on its current pick at the right — with the default first in the menu and every option's reason under it.
- **Motion.** Moving between steps is a `Reveal` at distance 10 per step. Mono values snap rather than tween.
- **It must not** wear chat framing (no bubbles, no composer, no thread), show a second loud frame, celebrate the last step (Ready is a mono summary and **Enter workspace**), or stagger its children.

### 10.21 Signals

Small graphics that stand in for a number or a phrase. Three rules hold for all of them:

- **A graphic replaces a figure only when its rough shape is enough.** Costs, times and anything waiting on the operator stay as text.
- **Its exact value is one step away:** on hover, and always in its accessible name.
- **Colour means what it means everywhere (§5).** A mark is grey unless something is live or wrong.

**Diff bar** (`DiffBar`). Lines added against removed, as a green and a red run. Under the pointer the numbers take the bar's place, with no tip. They also show while the control around it has keyboard focus, and always where nothing can hover. The bar is exactly as wide as its numbers, so the swap moves nothing. In a list of files the numbers stay beside the bar (`figures`), since they are compared row by row. A side with no lines is left out.

**Tick strip** (`TickStrip`). One mark per item, oldest first: bars for the steps of a run, squares for a list of tasks or a routine's last runs. Done is grey, live blinks in `info`, still to do is an outline, and failed is red. A failure that later work got past is hollow, because it no longer needs anyone. Past 24 marks the earlier ones become `+17`, and past 8 tasks the figure `3/12` says it better. Context the chassis put into a run is not a step and has no mark. Pointing at a mark names it.

**Work patterns** (`WorkPattern`). What a live turn is doing, as a moving picture six dots wide and four high:

| Kind | Picture |
|---|---|
| Thinking | three beats taking turns |
| Reading | one line passing over the page |
| Searching | a full field thinned to one find |
| Running | bits flipping in a register, one at a time |
| Sending | a note passed across, and the other side wakes up |
| Writing | lines filling in |
| Compacting | loose dots pressed into a block |

A pattern moves only while that work is happening, and always sits beside its words: nobody has to learn the pictures. Waiting on the operator is a still square, because nothing is happening. `Frames`, the one-character throbber, stays in the rail, buttons, menus and task rows, where the pictures would look alike. A tool's kind is set in `features/chat/toolWork.ts`.

**Progress bar** (`ProgressBar`). For work with a known end: 40 braille characters whose dots light one at a time, each character from its bottom row up, with the percentage beside them. It moves only when the value does. A share of something, such as a cache hit, is a `StackedBar` instead.

The dots are drawn (`DotGrid`), 2px wide and 1px apart in both directions. A font sets characters further apart than the dots inside one, which breaks a picture into pieces.

### States — all components

| State | Treatment |
|---|---|
| Default | `text` on `surface`, hairline `line` |
| Hover | `surface-raised`, eased (`motion-fast`) |
| Inactive | drop to `text-dim` |
| Selected | `surface-raised` + `text-bright` |
| Focus (keyboard) | `shadow-focus` — neutral, both modes |
| Alert | `accent-alert` on the value or border, never a fill |
| Loading | sans "Loading" with a stepped ellipsis, or a mono braille throbber — never an eased spinner. Work with a known end shows `ProgressBar` (§10.21) |
| Empty | a `label` naming what isn't there, and a sentence on where to start |

---

## 11. Diegetic detail

The sense that this is a real instrument comes from *content* that does a job, not from styling. Every detail here is a real value; nothing is invented to look technical.

Keep:

- **Precision values** — byte counts, token counts, latencies to the millisecond, a run's elapsed time
- **The version**, on home's plate
- **Asset IDs on framed plates only**: sign-in, the Private area and the 404. One scheme, `HEPH-<SUBSYSTEM>-<SEQ>`, declared in `frontend/src/ui/assetIds.ts`

**The budget:** at most one diegetic detail per panel, and it lives at the panel's edge — a footer line, a header's right slot — never between a label and its value. Terminal-HUD's mistake was letting atmosphere sit in the reading path. Set at `micro`/`meta` in `text-dim`, it becomes texture the eye skips until it wants it, which is exactly the intent.

### 11.1 The ambient field

A planet behind the quiet screens. It is atmosphere, not an instrument: the station bar (§10.13b) is what reports the platform's state.

**What it is.** A gas giant seen from orbit, rising out of the bottom-right corner: a disc about 0.96 of the viewport's height in radius (1.2 of its width on a narrow screen), centred on the right edge a quarter radius below the bottom, so only its upper-left shoulder shows. It reads as something just discovered at the edge of the view, not a planet placed in it. It is ordered-dithered on a 2px cell (half the base unit), each cell lit or unlit against a 4×4 Bayer threshold, shaded on the GPU one canvas pixel per cell and scaled up hard. The canvas covers only the planet and its halo, never the whole viewport (`DitherField`, its constants and geometry in `ui/theme/dither.ts`, the renderer in `ui/theme/dither-gl.ts`, the shaders in `ui/theme/dither-shader.ts`). Its cloud deck is turbulent belts rolled around nine vortices, lit raking from the left, so all of it that shows is day and the dither runs dense on the bright belts and sparse in their troughs, with a thin haze beyond the limb. The night side is always past the viewport's edge. A lit cell is `--dither-on` (`#1a1a1a` on Ink, `#e9e9e9` on Paper): clearly there, still below `--line`. Everywhere off the planet the page is its plain ground. Without WebGL2 it draws nothing.

**Where it is.** Behind home, sign-in, the 404 and a thread with nothing said yet: screens with little on them. Each asks for it with `useAmbientField`, and it fades in and out over 240ms; everywhere else the ground is plain and nothing is drawn. It is mounted once at the app root under everything in flow. The rail is glass over it (`.heph-rail-glass`), so it reads through as a blur. Opaque objects occlude it on purpose: panels and the composer keep their `bg-surface`, so the planet shows only in the gaps between them and never runs through a column of numbers. Dialogs, drawers, menus and toasts sit above it.

**What it says.**

- **Load.** The clouds turn faster with each live top-level thread (two for one waiting on the operator), up to twice their resting speed at five. The speed is integrated frame by frame, so a change of load never jumps the clouds.
- **Sub-agents.** Each live thread an agent spawned hangs one aurora curtain over the upper-left limb toward the pole, up to six, all on screen: a faint band of vertical rays that shimmers slowly. Spawned threads count here and nowhere else.
- **Events.** A top-level thread starting, finishing, failing or asking, and a reminder, task outcome or system notice, strikes lightning at a random spot on the visible disc, through the lit clouds: five flashes scattered a few dozen pixels apart over about a second, each flickering on 100ms beats and fading in 1.4s. Where on the planet carries no meaning.
- **Hue.** A flash's lit cells take its event's accent, and the aurora's take `--accent-nominal`, each `--dither-tint` of the way from `--dither-on` (4% on Ink, 3% on Paper). Near the ground that is a suggestion of hue and no more, which keeps it inside §5's rules: the field never carries a colour on its own, only the faint echo of one already said elsewhere. The cloud deck is never tinted.

**It turns.** The clouds rotate slowly while the window has focus (a full turn takes about half an hour at rest): the one stated exception to §8's "nothing runs while the operator is not looking". It redraws in hard steps (the machine register), and only when a cell would change: when the clouds at the mean rotation have moved one cell (one to three times a second), and every 100ms while lightning flashes. Between draws nothing runs. While the window is unfocused the clouds and the aurora's shimmer hold still, and only lightning or a change in what the platform is doing redraws, so an event still shows on a screen the operator glances at. Focus inside an embedded frame counts as focus. The bands shear against each other and swing back over half a turn, so the deck never shreds. It stops when the tab is hidden or no quiet screen is up, and under reduced motion holds a still frame with no lightning, changing only when the aurora does. Where the browser renders WebGL in software, it draws one still frame with no aurora or lightning, and redraws it only on a resize or a theme change.

**It costs nothing you can see.** It draws in a worker on an OffscreenCanvas, so its shader compiles and draws never touch the page's thread; the page only sends it the platform's state when that changes (`ui/theme/dither.worker.ts`, the pacing in `ui/theme/dither-loop.ts`). Where a worker can't draw WebGL2, as in Safari before 17, it draws on the page instead. A draw is a texture lookup per cell: the cloud deck is baked once into a texture and only looked up, and a slowly evolving second bake is made a few rows per draw and crossfaded in. Lightning redraws only the few patches it touches. Measured on an Apple M5 Max, the heaviest draw is under 0.07ms of GPU at 4K, under half a percent of a 144Hz frame. It asks for the integrated GPU on a machine with two.

**One figure, and no instruments.** The planet is the field's only figure: no marks, readouts or labels on or around it. Registration marks on a background read as the interface measuring something, and diegetic detail that *implies a readout* is a lie about what the product is doing.

---

## 12. Accessibility

- **Never encode meaning in hue alone.** Every accent is paired with a label, glyph, or position change — already required by §5.
- **Contrast floors:** `text` on `bg` ≥ 7:1, `text-bright` on `bg` ≥ 15:1, `text-dim` ≥ 4.5:1 and `mark-dim` ≥ 3:1 on every ground they are drawn on (`bg`, `surface`, `surface-sunken`, `surface-raised`), every accent on `bg` ≥ 4.5:1. Dim text is small, so it takes the small-text floor on its worst ground, not only on the page; a mark carries no words and takes the graphical floor. `contrast.test.ts` asserts both. Nothing lowers dim text further: no opacity on a key hint, and a disabled cell drops to `mark-dim`, not to a line colour. The tokens in §5 are tuned to pass; re-verify after any hue change. The accent half of that is now automated — `ui/theme/contrast.test.ts` asserts every shipped accent clears 4.5:1 in its own mode, so retuning one and forgetting to check fails the suite. **A user-set accent (§5) is warned about, never blocked**, and the warning is judged on the *displayed* (one-decimal) ratio so the verdict and the figure beside it can never contradict each other.
- **Focus is always visible.** `shadow-focus` is neutral and high-contrast in both modes; never suppress the ring without an equally visible replacement.
- **No text under 11px but the `plate` legend**, which names a region and is never the only way to tell what it is.
- **Reduced motion** collapses the human register (§8).
- Tabular figures and consistent alignment aid low-vision scanning; keep them.

---

## 13. Consistency

One thing has one name, one format and one way of behaving on every screen. Most of this is enforced by a check; the rest is marked *by review*. An exception is an entry in that check's own list with a reason, never an inline comment, and an entry that no longer matches anything fails too.

### Words

| Say | For | Not |
|---|---|---|
| Thread | one chat with Talos | conversation, chat, session ("Chat" is only the page's name and part of "Chat model") |
| Talos | the main assistant | the agent |
| Agent | a definition in Settings → Agents | |
| Sub-agent | a running child | agent, automaton |
| Task; routine | a checklist item; scheduled work | "task" for a routine |
| Project; folder | the scoped unit; a path on disk | workspace, directory ("workspace" is only the whole install) |
| Endpoint | a model server | provider, except the "Provider" type field and search providers |
| Chat, Background, Sub-agent, Search & memory model | the four model roles | main, utility, helper, embedding |
| Compact; collapse | a thread's context; the rail | fold |
| Put back | reverting files | re-enabling something |
| Delete; remove | destroy it; detach it and leave the original | both for one action |

A run is Queued, Running, Waiting, Done, Failed, Stopped or Limit reached, and running is always `info`. *Checks: the word and status rows in `frontend/tooling/lint/bans.ts`, over the text `vocabulary.ts` reads; `backend/tests/test_operator_wording.py` for HTTP errors and the backend's own exceptions; `lib/runState` holds the status words. Text returned by an ordinary helper, ternaries of status words, task against routine, and delete against remove, by review.*

### Look

- **Type** comes from `Text`'s `variant`: no family, size, capitals or tracking set by hand outside `ui/`. *Check: `bans.ts`.*
- **Voice.** A sentence is never in a mono `Text` (§2). *Check: `voice.ts`, for text written in place and for a `.description`, `.purpose`, `.hint`, `.note` or `.reason`. A sentence that arrives under another name, by review.*
- **Square and flat.** No radius or shadow class outside `ui/`. *Check: `bans.ts`.*
- **Strips** at the head of neighbouring columns end on the same pixel, and a view has at most one primary button (§10.3). *Check: the page walk.*
- **Signals.** Lines changed are a `DiffBar`, and braille comes from `~/ui` (§10.21). *Check: `bans.ts`. Whether a figure should be a graphic at all, by review.*
- **Panels** are never nested (§10.2), and a settings pane is made of `SettingRow`s (§10.2b). *By review.*

### Behaviour

- **Times and numbers** are local and 12-hour, through `~/lib/format`. *Check: `bans.ts` for `toLocale*String` and the other `to*String` date methods, `Intl.DateTimeFormat`, and reading hours or minutes. A sliced ISO string, by review.*
- **Saving.** A toggle, select or picker saves at once, stays silent on success, and reverts with a toast on failure. Typed fields have a Save button that is enabled only when something changed, then a toast. Text typed while a save runs is never lost: a field that stays uses `createDraft`, and a form that closes or clears wraps its fields in `SavingFields`. Such a form starts its save with `createFormSave`, so a late answer can't close one opened since. *Check: `bans.ts` for `props.onClose` after an `await` or in a `.then` without `sent.here()`; otherwise by review.*
- **Undo** reverses its own change on what is there now, and never restores an earlier copy of the whole. *By review.*
- **Questions.** What a dialog acts on is fixed when it opens, since the page can move behind it. One that names something a lock can hide passes `during`. *By review.*
- **Unsaved edits.** Closing or leaving asks "Discard your changes?" only when something was typed. *Check: `dirty` is a required prop of `Modal`, `Drawer` and `FramedOverlay`. A page calls `useUnsavedGuard`, by review.*
- **Confirming.** Ask first when an action can't be undone or writes outside Hephaestus. If it can be undone, act at once and offer Undo. The confirm button repeats the trigger's verb. *By review.*
- **Success toasts** appear only after the work succeeded. *Check: `bans.ts` for one in a `finally` block or `.finally()`; otherwise by review.*
- **Errors** read "Couldn't …" and give the backend's reason. *Checks: `bans.ts` for `instanceof Error`, `(err as Error).message` and `String(err)`; the page walk for a failed read's reason. A reason dropped in a `catch`, by review.*
- **Loading, empty, failed.** Use `Resource` or `DirectoryScreen`. A failed first read shows an error with Retry, never a spinner, an empty state or a zero. *Check: the page walk (`src/app/boot.smoke.test.ts`).* An empty state names the header's button by its label, or offers the control itself where no header has it. *By review.*
- **Copy** that names a button, page or setting uses its exact label. Settings paths read "Settings → Models". *By review.*
- **Links and shortcuts.** Page paths and settings sections are types, so a wrong one doesn't compile, and a key bound through `lib/keymap` has to be listed in `lib/shortcuts.ts`. *Checks: the type check; `bans.ts` for a path written as plain text.*
- **Layers.** Dialogs come from `~/ui`, so Esc closes the top one only. *Check: `bans.ts`.*
- **Small screens.** Every page works at 420px: nothing scrolls sideways and no control covers another. *Check: the page walk, at 420, 900 and 1440px.*

---

## 14. Token summary

```css
:root {
  /* ---- grid ---- */
  --space-1: 4px;  --space-2: 8px;   --space-3: 12px;  --space-4: 16px;
  --space-5: 20px; --space-6: 24px;  --space-8: 32px;

  /* ---- corners & borders (square = no radius, no token) ---- */
  --radius-full: 9999px;  /* the scrollbar thumb, and nothing else */
  --line-w: 1px;

  /* ---- the shell's strips, rules included ---- */
  --strip-h: 48px;    /* the head of every column (§10.3) */
  --station-h: 28px;  /* the station bar (§10.13b) */

  /* ---- the two voices ---- */
  --font-sans: "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, "SFMono-Regular", monospace;

  /* ---- type scale ---- */
  --type-title-size: 16px;      --type-title-lh: 24px;
  --type-micro-size: 11px;      --type-micro-lh: 16px;
  --type-caption-size: 11px;    --type-caption-lh: 16px;
  --type-plate-size: 10px;      --type-plate-lh: 14px;
  --type-meta-size: 11px;       --type-meta-lh: 16px;
  --type-label-size: 12px;      --type-label-lh: 16px;
  --type-body-size: 13px;       --type-body-lh: 20px;
  --type-readout-size: 20px;    --type-readout-lh: 28px;
  --type-readout-lg-size: 32px; --type-readout-lg-lh: 40px;
  --type-display-size: 40px;    --type-display-lh: 44px;
  --tracking-label: 0.08em;   /* uppercase mono meta only */
  --tracking-plate: 0.16em;   /* engraved panel labels */
  --tracking-tight: -0.02em;  /* display */

  /* ---- motion: human register ---- */
  --motion-fast: 120ms;
  --motion-base: 180ms;
  --ease: cubic-bezier(0.2, 0, 0, 1);
  /* ---- motion: machine register ---- */
  --motion-machine: 0ms;
  --ease-machine: steps(1, end);

  /* ---- INK (dark, default) ---- */
  --bg: #000000;         --surface: #0a0a0a;      --surface-raised: #161616;
  --surface-sunken: #0f0f0f;
  --surface-stripe: #0a0a0a;     --surface-selected: #1f1f1f;
  --line: #212121;       --line-strong: #333333;
  --text-dim: #858585;   --text: #a8a8a8;         --text-bright: #ffffff;
  --mark-dim: #6e6e6e;           /* non-text marks only */
  --text-reading: #d2d2d2;       /* prose only — 13.9:1 */
  --accent: #34d67f;
  --accent-nominal: #34d67f;  --accent-warn: #f2a93b;
  --accent-alert: #ff5c5c;    --accent-info: #5aa2ff;
  --accent-queue: #b48cff;    --accent-command: #2e68ff;
  --dither-on: #1a1a1a;  --dither-tint: 4%;    /* the ambient field, §11.1 */
  /* Each carries a 1px hairline ring first — the surface's edge, folded into the
     shadow so it costs no layout (§6). Floating things only. */
  --shadow-1: 0 0 0 1px rgb(255 255 255 / 0.05), 0 1px 2px rgb(0 0 0 / 0.6);
  --shadow-2: 0 0 0 1px rgb(255 255 255 / 0.07), 0 8px 32px rgb(0 0 0 / 0.8);
}

[data-theme="paper"] {
  --bg: #ffffff;         --surface: #ffffff;      --surface-raised: #f5f5f4;
  --surface-sunken: #f4f3f0;
  --surface-stripe: #f9f9f7;     --surface-selected: #e9e9e5;
  --line: #e4e4e1;       --line-strong: #cfcfcb;
  --text-dim: #6b6b67;   --text: #3d3d3a;         --text-bright: #000000;
  --mark-dim: #8a8a85;           /* non-text marks only */
  --text-reading: #343431;       /* prose only — 12.5:1 */
  --accent: #0b3d91;
  --accent-nominal: #0e7a46;  --accent-warn: #9a6510;
  --accent-alert: #c0342b;    --accent-info: #0f5fa8;
  --accent-queue: #6a3fb5;    --accent-command: #0b3d91;
  --dither-on: #e9e9e9;  --dither-tint: 3%;
  --shadow-1: 0 0 0 1px rgb(0 0 0 / 0.07), 0 1px 2px rgb(0 0 0 / 0.05),
    0 1px 1px rgb(0 0 0 / 0.04);
  --shadow-2: 0 0 0 1px rgb(0 0 0 / 0.08), 0 12px 32px -8px rgb(0 0 0 / 0.16),
    0 2px 6px rgb(0 0 0 / 0.06);
}

/* mode-invariant, derived. Blurred layers only — a zero-blur layer is a border (§6). */
:root, [data-theme="paper"] {
  --shadow-focus:
    0 0 8px 1px color-mix(in oklab, var(--text-bright) 13%, transparent),
    0 0 22px 5px color-mix(in oklab, var(--text-bright) 7%, transparent);
}
```

---

## Appendix A — One-line brief

> A space station's computer terminal on a strict 4px grid: mono controls, legends and readouts on square, ruled, banded panels under one unbroken line, with a station bar across the foot, and Helvetica for whatever there is to read; pure-neutral surfaces, hierarchy from size, weight and brightness, and color rationed to semantic state plus one accent per mode — phosphor green on black, instrument blue on white; shadow only on what floats; no glow; and motion in two registers, smooth and decelerating for what is read, instantaneous for the console.
