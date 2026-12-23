import type { JSX } from "@solidjs/web";
import { DraftsPanel } from "~/features/library";
import { failureText } from "~/features/library/model";
import { Resource } from "~/ui";
import {
  discardPluginDraft,
  publishPluginDraft,
  refreshPluginDrafts,
  usePluginDrafts,
} from "../data";

/** Plugins Talos wrote in `~/drafts/plugins`. */
export function PluginDraftsSection(): JSX.Element {
  const drafts = usePluginDrafts();
  return (
    <Resource
      data={drafts}
      loading={<></>}
      errorMessage="Couldn't load the plugin drafts"
      onRetry={refreshPluginDrafts}
    >
      {(rows) => (
        <DraftsPanel
          noun="plugin"
          kind="plugins"
          drafts={rows()}
          publish={(draft, digest) => publishPluginDraft(draft.name, digest)}
          discard={(draft) => discardPluginDraft(draft.name)}
          errorMessage={(err, what) => failureText(what, err)}
        />
      )}
    </Resource>
  );
}
