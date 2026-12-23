import { createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  confirmThen,
  discardThen,
  Drawer,
  errorText,
  Input,
  Row,
  SavingFields,
  Stack,
  Textarea,
  useUnsavedGuard,
} from "~/ui";
import {
  hasEdits,
  recipientError,
  type ComposeFields,
  type ComposeStart,
} from "../compose";
import { replyToMessage, sendMessage } from "../data";

export interface ComposeDrawerProps {
  start: ComposeStart;
  onClose: () => void;
}

export function ComposeDrawer(props: ComposeDrawerProps): JSX.Element {
  const isReply = () => props.start.replyTo !== null;
  const [to, setTo] = createSignal(() => props.start.to);
  const [subject, setSubject] = createSignal(() => props.start.subject);
  const [body, setBody] = createSignal(() => props.start.body);
  const [toError, setToError] = createSignal("");
  const [sending, setSending] = createSignal(false);

  const fields = (): ComposeFields => ({
    to: to(),
    subject: subject(),
    body: body(),
  });
  const dirty = () => hasEdits(props.start, fields());
  useUnsavedGuard(dirty);

  async function deliver(
    start: ComposeStart,
    draft: ComposeFields,
  ): Promise<void> {
    setSending(true);
    try {
      // Replying through the message keeps the provider's threading headers.
      if (start.replyTo) await replyToMessage(start.replyTo, draft.body);
      else
        await sendMessage({
          accountId: start.accountId,
          to: [draft.to.trim()],
          subject: draft.subject,
          body: draft.body,
        });
    } finally {
      setSending(false);
    }
  }

  async function send(): Promise<void> {
    if (sending()) return;
    const draft = fields();
    const start = props.start;
    const problem = isReply() ? "" : recipientError(draft.to);
    setToError(problem);
    if (problem) return;
    const sent = await confirmThen({
      title: "Send this message?",
      detail: `It goes to ${draft.to.trim()} and can't be taken back.`,
      confirmLabel: "Send",
      run: () => deliver(start, draft),
      success: "Message sent",
      failure: (err) => `Couldn't send the message: ${errorText(err)}`,
    });
    if (sent) props.onClose();
  }

  return (
    <Drawer
      open
      dirty={dirty()}
      dismissible={!sending()}
      onClose={() => props.onClose()}
      onSubmit={() => void send()}
      title={isReply() ? "Reply" : "Compose message"}
      side="right"
      footer={
        <Row gap={2}>
          <Button
            variant="ghost"
            disabled={sending()}
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            leading="send"
            pending={sending()}
            pendingLabel="Sending"
            onClick={() => void send()}
          >
            Send
          </Button>
        </Row>
      }
    >
      <Stack gap={4}>
        <SavingFields saving={sending()}>
          <Input
            label="To"
            value={to()}
            readonly={isReply()}
            onInput={(e) => {
              setTo(e.currentTarget.value);
              setToError("");
            }}
            placeholder="recipient@example.com"
            invalid={toError() !== ""}
            hint={toError() || undefined}
          />
          <Input
            label="Subject"
            value={subject()}
            readonly={isReply()}
            onInput={(e) => setSubject(e.currentTarget.value)}
            placeholder="Subject line"
          />
          <Textarea
            label="Body"
            rows={12}
            value={body()}
            onInput={(e) => setBody(e.currentTarget.value)}
          />
        </SavingFields>
      </Stack>
    </Drawer>
  );
}
