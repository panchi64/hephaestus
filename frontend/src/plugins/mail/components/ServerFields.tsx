import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Input, Row, Select } from "~/ui";
import type {
  AccountForm,
  AccountKind,
  FormProblems,
  SmtpSecurity,
} from "../accountForm";

/** Where to make the app password a preset needs. */
const PASSWORD_HINT: Partial<Record<AccountKind, string>> = {
  gmail:
    "An app password from your Google account, which needs 2-step verification on. Your normal password won't work.",
  icloud:
    "An app-specific password from your Apple account. Your normal password won't work.",
  fastmail:
    "An app password from Fastmail's settings. Your normal password won't work.",
};

/** The address, password and servers of an account that doesn't sign in elsewhere. */
export function ServerFields(props: {
  kind: AccountKind;
  form: AccountForm;
  problems: FormProblems;
  /** A password is already saved, so a blank one keeps it. */
  stored: boolean;
  onChange: (patch: Partial<AccountForm>) => void;
}): JSX.Element {
  const field = (key: keyof AccountForm) => ({
    get value() {
      return props.form[key];
    },
    get invalid() {
      return props.problems[key] !== undefined;
    },
    onInput: (e: { currentTarget: HTMLInputElement }) =>
      props.onChange({ [key]: e.currentTarget.value }),
  });
  const passwordHint = () =>
    props.problems.password ??
    (props.stored
      ? "Saved, and never shown again. Leave it blank to keep it."
      : PASSWORD_HINT[props.kind]);

  return (
    <>
      <Input
        label="Email address"
        type="email"
        autocomplete="off"
        placeholder="name@example.com"
        hint={props.problems.address}
        {...field("address")}
      />
      <Input
        label={props.kind === "jmap" ? "API token" : "Password"}
        type="password"
        autocomplete="new-password"
        hint={passwordHint()}
        {...field("password")}
      />
      <Show
        when={props.kind !== "jmap"}
        fallback={
          <Input
            label="JMAP address"
            placeholder="https://jmap.example.com/.well-known/jmap"
            hint={props.problems.sessionUrl}
            {...field("sessionUrl")}
          />
        }
      >
        <Row gap={2} align="start">
          <Input
            label="Incoming server (IMAP)"
            fieldClass="min-w-0 flex-1"
            placeholder="imap.example.com"
            hint={props.problems.imapHost}
            {...field("imapHost")}
          />
          <Input
            label="Port"
            inputmode="numeric"
            fieldClass="w-20 shrink-0"
            hint={props.problems.imapPort}
            {...field("imapPort")}
          />
        </Row>
        <Row gap={2} align="start">
          <Input
            label="Outgoing server (SMTP)"
            fieldClass="min-w-0 flex-1"
            placeholder="smtp.example.com"
            hint={props.problems.smtpHost}
            {...field("smtpHost")}
          />
          <Input
            label="Port"
            inputmode="numeric"
            fieldClass="w-20 shrink-0"
            hint={props.problems.smtpPort}
            {...field("smtpPort")}
          />
        </Row>
        <Select
          label="Outgoing security"
          value={props.form.smtpSecurity}
          options={[
            { value: "starttls", label: "STARTTLS (usually port 587)" },
            { value: "tls", label: "TLS (usually port 465)" },
          ]}
          onChange={(value) =>
            props.onChange({ smtpSecurity: value as SmtpSecurity })
          }
        />
        <Input
          label="User name"
          autocomplete="off"
          hint="Leave it blank when it is the email address."
          {...field("username")}
        />
      </Show>
    </>
  );
}
