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

export const BANS: Ban[] = [
  {
    // Reading the zone's name off `resolvedOptions()` formats nothing.
    selector:
      ":matches(CallExpression[callee.property.name=/^toLocale(Date|Time)?String$/], [callee.object.name='Intl'][callee.property.name='DateTimeFormat']:not(MemberExpression[property.name='resolvedOptions'] > *))",
    message:
      "Use a formatter from `~/lib/format`, such as `clockTime`, `dateTime`, `shortDate`, `compactCount` or `exactCount`.",
    allow: { "src/lib/format/**": "The formatters themselves." },
  },
  {
    selector:
      ":matches(JSXAttribute[name.name='role']:has(Literal[value=/^(alert)?dialog$/]), JSXAttribute[name.name='aria-modal'])",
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
    selector:
      "CallExpression[callee.object.name=/^(window|document|globalThis)$/][callee.property.name='addEventListener'][arguments.0.value=/^key(down|up|press)$/]",
    message:
      "Bind the key through `~/lib/keymap`, or `useOverlay` in `~/ui` for a layer's Esc.",
    allow: {
      "src/ui/**": "The overlay stack and the lightbox's arrow keys.",
      "src/lib/keymap.ts": "The app's one keydown listener.",
    },
  },
  {
    selector: "BinaryExpression[operator='instanceof'][right.name='Error']",
    message:
      "An API error is a plain object, so this never matches it. Use `errorText` from `~/ui`, or `isApiError` from `~/lib/api` with your own fallback.",
    allow: {
      "src/ui/components/Resource.tsx":
        "`errorText` itself: it checks `isApiError` first, then falls back to Error.",
      "src/features/chat/components/renderers/PdfViewer.tsx":
        "pdf.js throws real Errors, told apart by name.",
    },
  },
  {
    selector:
      "ObjectExpression > Property[key.name='running']:matches([value.value=/^[A-Z]/], :has(Property[key.name=/^(label|word|tag)$/]))",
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
      "TryStatement > BlockStatement.finalizer CallExpression[callee.object.name='toast'][callee.property.name='success']",
    message:
      "`finally` also runs after a failure. Put the success toast after the `await` in `try`, or use `confirmThen`.",
  },
  {
    selector:
      "BlockStatement > :has(AwaitExpression) ~ ExpressionStatement > CallExpression[callee.object.name='props'][callee.property.name='onClose']",
    message:
      "The form open by the time this answers can be another one. Begin the save with `createFormSave` from `~/lib/createFormSave`, and close only `if (sent.here())`.",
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
