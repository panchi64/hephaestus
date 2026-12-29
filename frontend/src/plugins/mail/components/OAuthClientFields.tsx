import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, copyToClipboard, Input, Row, Stack, Text } from "~/ui";
import { SERVICE_LABEL } from "../accountForm";
import type { OAuthClient, SignInService } from "../model";

const STEPS: Record<SignInService, string> = {
  google:
    "In Google Cloud, turn on the Gmail API, then create an OAuth client of type Web application with the redirect address below. Publish the app to production: while it is in testing, Google ends each sign-in after 7 days.",
  microsoft:
    "In Microsoft Entra, register an app for personal and work accounts, add the redirect address below under Web, then create a client secret.",
};

/** Sets up this install's registration with Google or Microsoft. */
export function OAuthClientFields(props: {
  client: OAuthClient;
  redirectUri: string;
  clientId: string;
  clientSecret: string;
  onClientId: (value: string) => void;
  onClientSecret: (value: string) => void;
}): JSX.Element {
  // Microsoft takes a plain http redirect for `localhost` alone.
  const needsLocalhost = () => {
    const { protocol, hostname } = new URL(props.redirectUri);
    return (
      props.client.service === "microsoft" &&
      protocol === "http:" &&
      hostname !== "localhost"
    );
  };
  return (
    <Stack gap={4}>
      <Text variant="caption" tone="dim" as="p">
        {STEPS[props.client.service]}
      </Text>
      <Show when={needsLocalhost()}>
        <Text variant="caption" tone="warn" as="p">
          Microsoft doesn't accept this redirect address. Open Hephaestus on
          localhost instead, then add the account from there.
        </Text>
      </Show>
      <Row gap={2} align="end">
        <Input
          label="Redirect address"
          readonly
          fieldClass="min-w-0 flex-1"
          value={props.redirectUri}
        />
        <Button
          onClick={() => copyToClipboard(props.redirectUri, "Redirect address")}
        >
          Copy
        </Button>
      </Row>
      <Input
        label="Client ID"
        autocomplete="off"
        value={props.clientId}
        onInput={(e) => props.onClientId(e.currentTarget.value)}
      />
      <Input
        label="Client secret"
        type="password"
        autocomplete="new-password"
        value={props.clientSecret}
        hint={
          props.client.hasSecret
            ? "Saved, and never shown again. Leave it blank to keep it."
            : "Sealed at rest and never shown again after saving."
        }
        onInput={(e) => props.onClientSecret(e.currentTarget.value)}
      />
      <div>
        <Button
          variant="ghost"
          size="sm"
          href={props.client.consoleUrl}
          external
          title={props.client.consoleUrl}
        >
          {`Open ${SERVICE_LABEL[props.client.service]}'s console ↗`}
        </Button>
      </div>
    </Stack>
  );
}
