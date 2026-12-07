import { onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { SplashHold } from "~/app/Splash";
import { loadOnboarding, onboardingCompleted } from "./data";
import { OnboardingScreen } from "./OnboardingScreen";

/** Between unlock and the app: the walkthrough while it is owed. A signal-driven branch,
 *  not a route, for the same reason the auth gate is one. */
export function OnboardingGate(props: { children: JSX.Element }): JSX.Element {
  onSettled(() => void loadOnboarding());
  return (
    <Show when={onboardingCompleted() !== null} fallback={<SplashHold />}>
      <Show when={onboardingCompleted()} fallback={<OnboardingScreen />}>
        {props.children}
      </Show>
    </Show>
  );
}
