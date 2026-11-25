import { Route } from "@solidjs/router";
import { lazy, type JSX } from "solid-js";

const AppGroupLayout = lazy(() => import("./routes/(app)"));

/** Every URL the app answers. `(app)` wraps its children in the auth gate and the shell;
 *  the rest render bare. */
export function Routes(): JSX.Element {
  return (
    <>
      <Route component={AppGroupLayout}>
        <Route
          path="/"
          component={lazy(() => import("./routes/(app)/index"))}
        />
        <Route
          path="/calendar"
          component={lazy(() => import("./routes/(app)/calendar"))}
        />
        <Route
          path="/chat"
          component={lazy(() => import("./routes/(app)/chat"))}
        />
        <Route
          path="/compare"
          component={lazy(() => import("./routes/(app)/compare"))}
        />
        <Route
          path="/email"
          component={lazy(() => import("./routes/(app)/email"))}
        />
        <Route
          path="/rag"
          component={lazy(() => import("./routes/(app)/rag"))}
        />
        <Route
          path="/tasks"
          component={lazy(() => import("./routes/(app)/tasks"))}
        />
      </Route>
      <Route
        path="/login"
        component={lazy(() => import("./routes/(auth)/login"))}
      />
      <Route
        path="/signup"
        component={lazy(() => import("./routes/(auth)/signup"))}
      />
      <Route path="/bench" component={lazy(() => import("./routes/bench"))} />
      <Route
        path="/dev/onboarding"
        component={lazy(() => import("./routes/dev/onboarding"))}
      />
      <Route path="*404" component={lazy(() => import("./routes/[...404]"))} />
    </>
  );
}
