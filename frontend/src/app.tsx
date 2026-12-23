import { Loading } from "solid-js";
import { Router } from "./routes";
import { ThemeProvider, Toaster, ConfirmHost, DitherField } from "~/ui";
import { usePageTitle } from "~/app/usePageTitle";
import { useFavicon } from "~/app/useFavicon";
import { SplashHold, SplashHost } from "~/app/Splash";
import {
  ambientAurora,
  ambientLoad,
  ambientShown,
  ambientStrikes,
} from "~/lib/stores/ambient";
import { useSession } from "~/lib/stores/session";
import { useToastLock } from "~/features/private";
import "./app.css";

/**
 * Root: theme bootstrap + per-route document title + Loading + the ambient field
 * behind the quiet screens (§11.1). Per-section chrome (app shell vs bare auth) is applied
 * by the route-group layout files in src/routes, not here.
 *
 * The root Loading's fallback holds the splash while the route's lazy chunk and any
 * read outside AppShell's inner boundary load. The rail's own lists never hold it:
 * they read settled copies and fill in once they land.
 */
export default function App() {
  return (
    <Router>
      {(props) => {
        usePageTitle();
        useFavicon();
        useToastLock(() => useSession().isAuthenticated);
        return (
          <ThemeProvider>
            <DitherField
              shown={ambientShown}
              load={ambientLoad}
              aurora={ambientAurora}
              strikes={ambientStrikes}
            />
            <Loading fallback={<SplashHold />}>{props.children}</Loading>
            <SplashHost />
            <Toaster />
            <ConfirmHost />
          </ThemeProvider>
        );
      }}
    </Router>
  );
}
