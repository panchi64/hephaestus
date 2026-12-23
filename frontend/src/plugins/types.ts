import type { Component } from "solid-js";
import type { NavItem } from "~/app/nav/types";
import type {
  SectionId,
  SettingsSection,
} from "~/app/settings-dialog/sections";
import type { EnvelopeLabel } from "~/features/chat/envelopeLabels";
import type { ToolEntry } from "~/features/chat/toolPresentation";
import type { IconName, WorkKind } from "~/ui";

/** The sections built-in plugins add, by the URL slug that opens each. */
export type PluginSectionId = "discord";

export interface PluginSettingsProps {
  /** Switches the settings dialog to another section. */
  openSection: (id: SectionId) => void;
}

/** A section a plugin adds to the settings dialog, shown only while it is on. */
export interface PluginSettingsSection extends SettingsSection<PluginSectionId> {
  component: Component<PluginSettingsProps>;
}

/** A page a plugin adds to the rail's COMMS area. */
export interface PluginPage extends NavItem {
  /** Listed ahead of the area's core pages rather than after them. */
  lead?: boolean;
}

/** The UI a built-in plugin brings to the shell. Each field is one kind of
 *  contribution the shell knows how to render; a plugin fills in the ones it has. */
export interface BuiltinPluginUi {
  /** The backend plugin's name, as `/plugins/builtin` lists it. */
  name: string;
  /** Mirrors the backend's `default_enabled`; assumed until the switches load. */
  defaultEnabled?: boolean;
  nav?: PluginPage[];
  /** Its tool category's glyph and preparing phrase in the transcript, and the kind of
   *  work most of its tools do. */
  toolCategory?: {
    name: string;
    icon: IconName;
    preparing: string;
    work: WorkKind;
  };
  /** Transcript rows for its tools, by namespaced tool name. */
  tools?: Record<string, ToolEntry>;
  /** The tools whose kind of work differs from the category's. */
  toolWork?: Record<string, WorkKind>;
  /** How an untrusted part its turns carry is labelled, by the part's source. */
  envelopes?: Record<string, EnvelopeLabel>;
  /** A section it adds to the settings dialog's CONNECTIONS group. */
  settings?: PluginSettingsSection;
}
