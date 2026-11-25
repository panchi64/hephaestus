# Frontend

A client-only Solid app. Bun is the runtime, bundler, dev server, test runner, type checker
and formatter; ESLint is the linter.

```bash
bun install
bun run dev          # dev server on 127.0.0.1:5173 (--host, --port)
bun run build        # production bundle in dist/
bun run start        # serves dist/

bun run typecheck    # bun check
bun run lint         # eslint + bun fmt --check
bun run format       # bun fmt
bun run test         # unit tests
bun run test:smoke   # boots the dev server in a headless WebView
```

The backend is a separate origin. Set `PUBLIC_API_BASE` to point at one other than
`http://127.0.0.1:8000`; `tooling/document.ts` writes it into the page shell.

Bun has no Solid JSX transform, so `tooling/solidJsx.ts` runs `babel-preset-solid` as a
bundler plugin. Bun also does not bundle `new Worker(new URL(...))`, so the two workers are
served from fixed URLs listed in `tooling/paths.ts`.
