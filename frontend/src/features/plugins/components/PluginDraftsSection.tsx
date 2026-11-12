import type { JSX } from "solid-js";
import { DraftsPanel } from "~/features/library";
import { settled } from "~/lib/resource";
import {
  discardPluginDraft,
  pluginErrorMessage,
  publishPluginDraft,
  usePluginDrafts,
} from "../data";

/** Plugins Talos wrote in `~/drafts/plugins`. */
export function PluginDraftsSection(): JSX.Element {
  const drafts = usePluginDrafts();
  return (
    <DraftsPanel
      noun="plugin"
      kind="plugins"
      drafts={settled(drafts) ?? []}
      publish={(draft, digest) => publishPluginDraft(draft.name, digest)}
      discard={(draft) => discardPluginDraft(draft.name)}
      errorMessage={pluginErrorMessage}
    />
  );
}
