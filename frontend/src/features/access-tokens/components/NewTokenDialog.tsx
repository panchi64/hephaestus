import type { JSX } from "@solidjs/web";
import {
  Button,
  confirm,
  copyToClipboard,
  Modal,
  Stack,
  Text,
  useUnsavedGuard,
} from "~/ui";
import type { IssuedAccessToken } from "../model";

const askToLeave = (): Promise<boolean> =>
  confirm({
    title: "Leave without the token?",
    detail:
      "It can't be shown again. If you haven't copied it, you will have to issue a new one.",
    confirmLabel: "Leave",
    cancelLabel: "Stay",
    tone: "alert",
  });

/** The one showing of a new token. It closes by Done alone, and Back or a closed tab asks,
 *  since the token can't be shown again. */
export function NewTokenDialog(props: {
  token: IssuedAccessToken | null;
  onDone: () => void;
}): JSX.Element {
  useUnsavedGuard(() => props.token !== null, askToLeave);
  const copy = () => {
    if (props.token) void copyToClipboard(props.token.token, "Token");
  };
  return (
    <Modal
      open={props.token !== null}
      onClose={props.onDone}
      dirty={false}
      dismissible={false}
      title="Copy your token now"
      class="max-w-lg"
    >
      <Stack gap={3}>
        <Text variant="caption" tone="warn">
          This is the only time the token is shown. Copy it before you click
          Done: the server keeps only a one-way hash. If you lose it, issue a
          new one.
        </Text>
        <Text
          variant="micro"
          tone="bright"
          class="bg-raised p-3 break-all select-all"
        >
          {props.token?.token}
        </Text>
        <Text variant="caption" tone="dim">
          Send it as an Authorization header: Bearer &lt;token&gt;
        </Text>
        <div class="flex justify-end gap-2">
          <Button variant="ghost" leading="copy" onClick={copy}>
            Copy
          </Button>
          <Button variant="primary" onClick={props.onDone}>
            Done
          </Button>
        </div>
      </Stack>
    </Modal>
  );
}
