import { defineConfig } from "eslint/config";
import tseslint from "typescript-eslint";
import solid from "eslint-plugin-solid/configs/v2";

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
        "warn",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
    },
  },
  {
    // These two render markdown and highlighted code that the pipeline has already
    // sanitized; there is no way to mount that HTML without `innerHTML`.
    files: [
      "src/ui/components/Markdown.tsx",
      "src/ui/components/CodeBlock.tsx",
    ],
    rules: { "solid/no-innerhtml": "off" },
  },
  {
    // Tests read stores and signals directly to assert on them; there is no owner to track.
    files: ["src/**/*.test.ts"],
    rules: { "solid/reactivity": "off" },
  },
);
