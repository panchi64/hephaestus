import { defineConfig } from "eslint/config";
import tseslint from "typescript-eslint";
import solid from "eslint-plugin-solid/configs/typescript";

export default defineConfig(
  {
    ignores: [
      "node_modules/**",
      ".nitro/**",
      ".output/**",
      "dist/**",
      "public/**",
    ],
  },
  ...tseslint.configs.recommended,
  {
    files: ["src/**/*.{ts,tsx}"],
    ...solid,
    rules: {
      ...solid.rules,
      "solid/components-return-once": "error",
      // Underscore-prefixed args/vars are intentional placeholders.
      "@typescript-eslint/no-unused-vars": [
        "warn",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
    },
  },
  {
    // Markdown and CodeBlock render HTML the pipeline has already sanitized, and the
    // document entry inlines the constant pre-paint script; none can avoid `innerHTML`.
    files: [
      "src/ui/components/Markdown.tsx",
      "src/ui/components/CodeBlock.tsx",
      "src/entry-server.tsx",
    ],
    rules: { "solid/no-innerhtml": "off" },
  },
);
