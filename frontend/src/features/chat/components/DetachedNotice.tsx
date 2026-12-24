import type { JSX } from "@solidjs/web";
import { Button, Icon, Text } from "~/ui";

/** Under a turn whose connection was lost for good, with the way back to it. */
export function DetachedNotice(props: {
  onReconnect: () => void;
}): JSX.Element {
  return (
    <div class="flex items-center gap-2 text-alert">
      <Icon name="warning" size={12} />
      <Text variant="caption" tone="alert">
        Connection lost. The reply may still be running.
      </Text>
      <Button variant="ghost" size="sm" onClick={() => props.onReconnect()}>
        Reconnect
      </Button>
    </div>
  );
}
