/** What the page walk (`src/app/boot.smoke.test.ts`) lets through. An entry that no longer
 *  applies fails the walk, so both lists only shrink. */

/** Pages with no read of their own, so nothing on them can fail to load. */
export const READS_NOTHING: Record<string, string> = {
  "/bench": "a synthetic thread, for profiling",
  "/dev/onboarding": "answers its own reads in the browser",
  "/no-such-page": "static",
  "settings: appearance": "kept in this browser",
  "settings: keyboard": "a fixed list",
  "settings: data": "only deletes",
};

export interface KnownFailure {
  pages: string[];
  check: string;
  reason: string;
}

export const KNOWN_FAILURES: KnownFailure[] = [
  {
    pages: ["/"],
    check: "failed read",
    reason: "Activity stays on “Loading activity”.",
  },
  {
    pages: ["the rail"],
    check: "failed read",
    reason: "The thread list stays on “Loading” under a count of 0.",
  },
  {
    pages: ["/chat"],
    check: "failed read",
    reason: "The composer says “no model” and “No project”.",
  },
  {
    pages: ["/compare"],
    check: "failed read",
    reason: "Both sides say “No model” and “No response yet”.",
  },
  {
    pages: ["/tasks"],
    check: "failed read",
    reason: "The band above the error counts 0 of everything.",
  },
  {
    pages: ["settings: mcp", "settings: integrations"],
    check: "failed read",
    reason: "The header counts 0 above the error.",
  },
  {
    pages: ["settings: models"],
    check: "failed read",
    reason: "Every role says “No model”, as if none were set.",
  },
  {
    pages: [
      "settings: chat",
      "settings: offline",
      "settings: private-chats",
      "settings: platform-vm",
    ],
    check: "failed read",
    reason: "Stays on “Loading”.",
  },
  {
    pages: ["/chat/sample", "/rag", "settings: backup"],
    check: "reason left out",
    reason: "The error says what failed but not why.",
  },
  {
    pages: ["/", "/chat", "/chat/sample"],
    check: "overlap at 420px",
    reason: "The composer's controls run into each other beside the open rail.",
  },
  {
    pages: ["/", "/chat", "/chat/sample", "/compare", "/rag", "/tasks"],
    check: "sideways scroll at 420px",
    reason: "The open rail leaves the page 168px.",
  },
  {
    pages: ["/dev/onboarding"],
    check: "sideways scroll at 420px",
    reason: "The walkthrough keeps its step list beside the step.",
  },
  {
    pages: [
      "settings: appearance",
      "settings: chat",
      "settings: offline",
      "settings: keyboard",
      "settings: models",
      "settings: agent-tools",
      "settings: skills",
      "settings: agents",
      "settings: plugins",
      "settings: workflows",
      "settings: projects",
      "settings: memory",
      "settings: mcp",
      "settings: integrations",
      "settings: web-search",
      "settings: discord",
      "settings: vault",
      "settings: private-chats",
      "settings: service-keys",
      "settings: access-tokens",
      "settings: backup",
      "settings: data",
      "settings: platform-vm",
      "settings: health",
    ],
    check: "sideways scroll at 420px",
    reason: "The dialog keeps its section list beside the section.",
  },
  {
    pages: ["/dev/onboarding"],
    check: "Solid diagnostic",
    reason: "The walkthrough reads signals outside tracking.",
  },
];
