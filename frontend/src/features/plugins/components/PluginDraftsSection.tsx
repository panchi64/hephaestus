import type { JSX } from "@solidjs/web";
import { DraftsPanel } from "~/features/library";
import { createSettled } from "~/lib/settled";
import {
  discardPluginDraft,
  pluginErrorMessage,
  publishPluginDraft,
  usePluginDrafts,
} from "../data";

/** Plugins Talos wrote in `~/drafts/plugins`. */
export function PluginDraftsSection(): JSX.Element {
  const drafts = createSettled(usePluginDrafts());
  return (
    <DraftsPanel
      noun="plugin"
      kind="plugins"
      drafts={drafts.value() ?? []}
      publish={(draft, digest) => publishPluginDraft(draft.name, digest)}
      discard={(draft) => discardPluginDraft(draft.name)}
      errorMessage={pluginErrorMessage}
    />
  );
}
