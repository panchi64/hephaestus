import type { BuiltinPluginUi } from "../types";

export const mailPlugin: BuiltinPluginUi = {
  name: "mail",
  nav: [
    {
      label: "Email",
      href: "/email",
      icon: "mail",
      description: "Read and send email",
      connected: true,
      lead: true,
    },
  ],
  toolCategory: {
    name: "mail",
    icon: "mail",
    preparing: "Preparing a mail action",
    work: "read",
  },
  toolWork: { mail_mark: "write", mail_send: "send" },
  tools: {
    mail_list: {
      icon: "mail",
      label: "Inbox",
      keys: ["folder", "account_id"],
      noun: ["message", "messages"],
      preparing: "Choosing a mailbox to list",
    },
    mail_mark: {
      icon: "mail",
      label: "Mark mail",
      keys: ["message_id"],
      preparing: "Marking a message",
    },
    mail_read: {
      icon: "mail",
      label: "Read mail",
      keys: ["message_id"],
      preparing: "Opening a message",
    },
    mail_send: {
      icon: "send",
      label: "Send mail",
      keys: ["subject", "to", "explanation"],
      preparing: "Writing an email",
    },
  },
};
