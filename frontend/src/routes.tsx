import { createRouter } from "@solidjs/router";
import { lazy } from "solid-js";

/** Every URL the app answers. `(app)` wraps its children in the auth gate and the shell;
 *  the rest render bare. */
export const Router = createRouter({
  routes: [
    {
      path: "/",
      component: lazy(() => import("./routes/(app)")),
      children: [
        { path: "/", component: lazy(() => import("./routes/(app)/index")) },
        {
          path: "/calendar",
          component: lazy(() => import("./routes/(app)/calendar")),
        },
        // One entry for every thread, so the room stays mounted between them.
        {
          path: "/chat/:threadId?",
          component: lazy(() => import("./routes/(app)/chat")),
        },
        {
          path: "/compare",
          component: lazy(() => import("./routes/(app)/compare")),
        },
        {
          path: "/email",
          component: lazy(() => import("./routes/(app)/email")),
        },
        { path: "/rag", component: lazy(() => import("./routes/(app)/rag")) },
        {
          path: "/tasks",
          component: lazy(() => import("./routes/(app)/tasks")),
        },
      ],
    },
    {
      path: ["/login", "/signup"],
      component: lazy(() => import("./routes/(auth)/login")),
    },
    { path: "/bench", component: lazy(() => import("./routes/bench")) },
    {
      path: "/dev/onboarding",
      component: lazy(() => import("./routes/dev/onboarding")),
    },
    { path: "*404", component: lazy(() => import("./routes/[...404]")) },
  ],
});

type AppRoute = (typeof Router.routes)[0]["children"][number]["path"];
type WithoutParams<Path extends string> =
  Path extends `${infer Page}/:${string}` ? Page : Path;

/** The pages in the shell. A link inside the app names one, so it can't lead nowhere. */
export type PagePath = WithoutParams<AppRoute>;
