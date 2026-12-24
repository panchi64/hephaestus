import { defineConfig } from "eslint/config";
import tseslint from "typescript-eslint";
import solid from "eslint-plugin-solid/configs/v2";
import { banConfigs } from "./tooling/lint/bans.ts";
import { vocabulary } from "./tooling/lint/vocabulary.ts";
import { voice } from "./tooling/lint/voice.ts";

export default defineConfig(
  {
    ignores: ["node_modules/**", ".build/**", "dist/**", "public/**"],
  },
  ...tseslint.configs.recommended,
  {
    files: ["src/**/*.{ts,tsx}"],
    ...solid,
    rules: {
      ...solid.rules,
      "solid/components-return-once": "error",
      "solid/reactivity": "error",
      "solid/no-unused-signal": "error",
      "solid/no-restated-default-options": "error",
      "solid/prefer-structured-class": "error",
      // Underscore-prefixed args/vars are intentional placeholders.
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
    },
  },
  // Every ban and its exceptions live in `tooling/lint/bans.ts`; inline ones do nothing.
  {
    linterOptions: { noInlineConfig: true },
    plugins: { hephaestus: { rules: { vocabulary, voice }} },
  },
  ...banConfigs(),
  {
    // Tests read stores and signals directly to assert on them; there is no owner to track.
    files: ["src/**/*.test.ts"],
    rules: { "solid/reactivity": "off" },
  },
);
