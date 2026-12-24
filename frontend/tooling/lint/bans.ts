import type { Linter } from "eslint";

/** One banned thing: a syntax `selector` or a `word` in operator-visible text, with what to
 *  use instead, or an installed `rule` that needs exceptions. */
export type Ban = {
  /** Where it is allowed: a file or a `dir/**`, and why. Entries must still match. */
  allow?: Record<string, string>;
} & (
  | { selector: string; message: string }
  | { word: RegExp; message: string }
  | { rule: string }
);

const CLOSE =
  "CallExpression[callee.object.name='props'][callee.property.name='onClose']";
const UNLESS_HERE = ":not(:has(CallExpression[callee.property.name='here']))";
const AFTER_AWAIT = "BlockStatement > :has(AwaitExpression) ~";

/** A class in a `class` attribute, whole, with or without variants (`md:`). */
const classNamed = (name: string): string => {
  const re = `/(^|[ :])(${name})( |$)/`;
  return `JSXAttribute[name.name='class'] :matches(Literal[value=${re}], TemplateElement[value.raw=${re}])`;
};

export const BANS: Ban[] = [
  {
    // Reading the zone's name off `resolvedOptions()` formats nothing.
    selector:
      ":matches(CallExpression[callee.property.name=/^to(Locale(Date|Time)?|Date|Time|UTC)String$/], [callee.object.name='Intl'][callee.property.name='DateTimeFormat']:not(MemberExpression[property.name='resolvedOptions'] > *))",
    message:
      "Use a formatter from `~/lib/format`, such as `clockTime`, `dateTime`, `shortDate`, `compactCount` or `exactCount`.",
    allow: { "src/lib/format/**": "The formatters themselves." },
  },
  {
    selector:
      "CallExpression[callee.property.name=/^get(UTC)?(Hours|Minutes)$/]",
    message:
      "Show a time of day with `clockTime` or `dateTime` from `~/lib/format`, which are 12-hour.",
    allow: {
      "src/lib/format/**": "The formatters themselves.",
      "src/plugins/routines/schedule.ts":
        "The value of a `datetime-local` input, which must be 24-hour.",
      "src/features/calendar/eventForm.ts":
        "The values of `time` inputs, which must be 24-hour.",
      "src/features/dashboard/greetings.ts":
        "Picks a greeting by the hour and shows no time.",
    },
  },
  {
    selector:
      ":matches(JSXAttribute[name.name='role']:has(Literal[value=/^(alert)?dialog$/]), JSXAttribute[name.name='aria-modal'], JSXOpeningElement[name.name='dialog'], CallExpression[callee.property.name='showModal'])",
    message:
      "Use `Modal`, `Drawer`, `FramedOverlay` or `confirm` from `~/ui`, so Esc closes the top layer only.",
    allow: {
      "src/ui/**": "The overlays themselves.",
      "src/app/AppShell.tsx":
        "The rail over a narrow page is the one instance that must keep running, which no overlay in `~/ui` offers.",
      "src/app/plugin-windows/PluginWindow.tsx":
        "A plugin's window floats beside the page and is not modal, which no overlay in `~/ui` offers.",
      "src/features/chat/components/ChatViewportMounts.tsx":
        "The side panel becomes a sheet in place on small screens; remounting it in an overlay would reload what it shows.",
    },
  },
  {
    // A listener on an element the component owns is not a shortcut.
    selector:
      ":matches(CallExpression[callee.object.name=/^(window|document|globalThis)$/][callee.property.name='addEventListener'], CallExpression[callee.object.property.name='body'][callee.property.name='addEventListener'], CallExpression[callee.name='addEventListener'])[arguments.0.value=/^key(down|up|press)$/], AssignmentExpression:matches([left.name=/^onkey(down|up|press)$/], [left.property.name=/^onkey(down|up|press)$/])",
    message:
      "Bind the key through `~/lib/keymap`, or `useOverlay` in `~/ui` for a layer's Esc.",
    allow: {
      "src/ui/**": "The overlay stack and the lightbox's arrow keys.",
      "src/lib/keymap.ts": "The app's one keydown listener.",
    },
  },
  {
    selector:
      ":matches(BinaryExpression[operator='instanceof'][right.name='Error'], MemberExpression[property.name='message'] > TSAsExpression.object[typeAnnotation.typeName.name='Error'], CallExpression[callee.name='String'][arguments.0.name=/^(e|err|error)$/])",
    message:
      "An API error is a plain object, not an `Error`, so this loses its reason. Use `errorText` from `~/ui`, or `isApiError` from `~/lib/api` with your own fallback.",
    allow: {
      "src/ui/components/Resource.tsx":
        "`errorText` itself: it checks `isApiError` first, then falls back to Error.",
      "src/features/chat/components/renderers/PdfViewer.tsx":
        "pdf.js throws real Errors, told apart by name.",
    },
  },
  {
    selector:
      "ObjectExpression > Property:matches([key.name='running'], [key.value='running']):matches([value.value=/^[A-Z]/], :has(Property[key.name=/^(label|word|tag)$/]))",
    message:
      "Take the status word from `runStateSpec` in `~/lib/runState` instead of a local table.",
    allow: { "src/lib/runState.ts": "The shared table." },
  },
  {
    selector:
      "TSUnionType:has(> TSLiteralType[literal.value='running']):has(> TSLiteralType[literal.value=/^(queued|awaiting_input|blocked|cancelled|stopped)$/])",
    message:
      "Use `RunState`, `ChatActivity` or `SubagentRunStatus` from `~/lib/runState` instead of a local status union.",
    allow: {
      "src/lib/runState.ts": "The shared unions.",
      "src/ui/components/RailRow.tsx":
        "A row's glyphs, which also cover checklists; `runState` imports `~/ui`, not the reverse.",
    },
  },
  {
    selector:
      "MemberExpression[object.property.name='clipboard'][property.name='writeText']",
    message:
      "Use `copyToClipboard` from `~/ui`, which waits for the copy before saying it worked.",
    allow: { "src/ui/clipboard.ts": "The helper itself." },
  },
  {
    selector:
      ":matches(TryStatement > BlockStatement.finalizer, CallExpression[callee.property.name='finally'] > :function) CallExpression[callee.object.name='toast'][callee.property.name='success']",
    message:
      "`finally` also runs after a failure. Put the success toast after the `await` in `try`, or use `confirmThen`.",
  },
  {
    selector: [
      `${AFTER_AWAIT} ExpressionStatement > ${CLOSE}`,
      `${AFTER_AWAIT} IfStatement${UNLESS_HERE} ${CLOSE}`,
      `IfStatement:has(> AwaitExpression.test) ${CLOSE}`,
      `CallExpression[callee.property.name='then'] > :function ${CLOSE}:not(IfStatement:has(CallExpression[callee.property.name='here']) CallExpression)`,
      "CallExpression[callee.property.name='then'] > MemberExpression.arguments[object.name='props'][property.name='onClose']",
    ].join(", "),
    message:
      "The form open by the time this answers can be another one. Begin the save with `createFormSave` from `~/lib/createFormSave`, and close only `if (sent.here())`.",
    allow: {
      "src/plugins/mail/components/ComposeDrawer.tsx":
        "The drawer can't be dismissed while a send runs, so it is still the one that sent.",
    },
  },
  {
    // "/" alone is home, which is always there.
    selector:
      ":matches(JSXAttribute[name.name='href'], JSXAttribute[name.name='href'] > JSXExpressionContainer, CallExpression[callee.name='navigate']) > :matches(Literal[value=/^\\u002F[a-z]/], TemplateLiteral[quasis.0.value.raw=/^\\u002F[a-z]/])",
    message:
      'Nothing checks that this page exists. Write it as a `PagePath` from `~/routes`, such as `"/calendar" satisfies PagePath`; a settings section opens with `useSettingsRoute`.',
  },
  {
    word: /\bconversations?\b/i,
    message: 'Say "thread", not "conversation".',
  },
  {
    word: /\b[Cc]hats\b|\bchat\b(?! models?\b)|\bChat (?!models?\b)[a-z]/,
    message:
      'Say "thread", not "chat". "Chat" is only the page\'s name and part of "Chat model".',
  },
  {
    word: /(?<!\b(browser|sign-in) )\bsessions?\b/i,
    message:
      'Say "thread", not "session". For the other kinds, say "browser session" or "sign-in session".',
  },
  {
    word: /\bautomat(on|ons|a)\b/i,
    message: 'Say "sub-agent", not "automaton".',
  },
  {
    word: /\bthe (main )?agent\b/i,
    message:
      'Say "Talos" for the main assistant, or "sub-agent" for a running child.',
    allow: {
      "src/features/agents/**": "Here an agent is a definition from Settings.",
    },
  },
  {
    word: /\bdirector(y|ies)\b/i,
    message: 'Say "folder", not "directory".',
  },
  {
    word: /\bworkspaces?\b/i,
    message: 'Say "project" or "folder", not "workspace".',
    allow: {
      "src/app/AuthLayout.tsx": "The whole install, before unlocking.",
      "src/features/auth/**": "The whole install, which these screens unlock.",
      "src/features/backup/**": "The whole install, which a backup covers.",
      "src/features/onboarding/**": "The whole install, which setup creates.",
    },
  },
  {
    word: /^(?!\s*Provider\s*$)[^]*(?<!\bsearch )\bproviders?\b/i,
    message:
      'Say "endpoint", not "provider". "Provider" is only the type field and a search provider.',
    allow: {
      "src/features/settings/components/SearchProvidersPanel.tsx":
        "Every provider here is a search provider.",
    },
  },
  {
    word: /\b(main|utility|helper|embedding) (models?|roles?)\b/i,
    message:
      'Name the role "Chat model", "Background model", "Sub-agent model" or "Search & memory model".',
  },
  {
    word: /\b(un)?fold(s|ed|ing)?\b/i,
    message:
      'Say "compact" for a thread\'s context, or "collapse" for the rail.',
  },
  {
    selector: classNamed(
      "font-(mono|sans)|text-(title|label|micro|plate|meta|code|caption|body|prose|readout|display|xs|sm|base|lg|xl|\\[\\d)[^ ]*|uppercase|tracking-[^ ]+",
    ),
    message:
      "Type is set by `Text`'s `variant` from `~/ui`: its family, size, caps and tracking.",
    allow: {
      "src/ui/**": "Where the type scale is written.",
      "src/routes/bench.tsx": "A profiling page with its own overlay.",
      "src/features/chat/components/ComposerHeaderStatus.tsx":
        "The composer's plate sets the type; its buttons only restore the caps a button drops.",
    },
  },
  {
    selector: classNamed("rounded(-[^ ]+)?|shadow-[^ ]+"),
    message:
      "Everything is square and flat. Set state with a panel's `state` or a surface, and use an overlay from `~/ui` for what floats.",
    allow: {
      "src/ui/**": "Focus rings and the overlays.",
      "src/app/AppShell.tsx": "The rail floats over a narrow page.",
      "src/app/plugin-windows/PluginWindow.tsx": "The window floats.",
    },
  },
  {
    selector:
      "JSXOpeningElement[name.name=/^(Page|SettingsPageHeader)$/] > JSXAttribute[name.name='actions'] JSXOpeningElement[name.name='Button'] > JSXAttribute[name.name='size']",
    message: "A header's buttons are all one size, the default. Drop `size`.",
  },
  {
    // A minus sign, or a lone hyphen, right before a value.
    selector:
      ":matches(JSXText[value=/(\\u2212|^\\s+-)$/], TemplateElement[tail=false][value.raw=/\\u2212$/])",
    message:
      "Show lines added and removed with `DiffBar` from `~/ui`, which gives the numbers on hover and to a screen reader.",
    allow: { "src/ui/**": "The bar itself, and the head of each hunk." },
  },
  {
    selector:
      ":matches(Literal[value=/[\\u2801-\\u28ff]/], TemplateElement[value.raw=/[\\u2801-\\u28ff]/], JSXText[value=/[\\u2801-\\u28ff]/])",
    message:
      "Use `WorkPattern`, `ProgressBar` or `Frames` from `~/ui`: a font spaces braille unevenly, and these say what they show.",
    allow: { "src/ui/**": "The spinner's frames." },
  },
  {
    rule: "hephaestus/voice",
  },
  {
    rule: "solid/no-innerhtml",
    allow: {
      "src/ui/components/Markdown.tsx": "Its HTML is already sanitized.",
      "src/ui/components/CodeBlock.tsx": "Its HTML is already sanitized.",
    },
  },
];

/** Never shown to the operator, or never shipped. */
const IGNORES = [
  "**/*.test.ts",
  "**/__fixtures__/**",
  "src/dev/**",
  "src/routes/dev/**",
];

const covers = (glob: string, path: string): boolean =>
  glob === path || (glob.endsWith("/**") && path.startsWith(glob.slice(0, -2)));

function rulesFor(bans: Ban[], path?: string): Linter.RulesRecord {
  const allowed = (ban: Ban) =>
    path !== undefined &&
    Object.keys(ban.allow ?? {}).some((glob) => covers(glob, path));
  const active = bans.filter((ban) => !allowed(ban));
  const rules: Linter.RulesRecord = {
    "no-restricted-syntax": [
      "error",
      ...active.flatMap((ban) =>
        "selector" in ban
          ? [{ selector: ban.selector, message: ban.message }]
          : [],
      ),
    ],
    "hephaestus/vocabulary": [
      "error",
      active.flatMap((ban) =>
        "word" in ban ? [{ word: ban.word, message: ban.message }] : [],
      ),
    ],
  };
  for (const ban of bans)
    if ("rule" in ban) rules[ban.rule] = allowed(ban) ? "off" : "error";
  return rules;
}

/** ESLint keeps only the last options a file is given for a rule, so each allowed path
 *  gets a block restating every ban that still holds there. Broader paths come first. */
export function banConfigs(bans: Ban[] = BANS): Linter.Config[] {
  const paths = new Set(bans.flatMap((ban) => Object.keys(ban.allow ?? {})));
  return [
    { files: ["src/**/*.{ts,tsx}"], ignores: IGNORES, rules: rulesFor(bans) },
    ...[...paths]
      .sort((a, b) => a.length - b.length)
      .map((path) => ({
        files: [path],
        ignores: IGNORES,
        rules: rulesFor(bans, path),
      })),
  ];
}
