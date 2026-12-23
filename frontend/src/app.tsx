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

/** The root Loading holds the splash for the route chunk and reads outside AppShell's inner
 *  boundary; the rail's lists never hold it, since they read settled copies. */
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
