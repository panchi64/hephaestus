import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { createSettled } from "~/lib/settled";
import { relativeTime, shortDate } from "~/lib/format";
import {
  Button,
  confirmThen,
  EmptyState,
  errorText,
  LoadingText,
  Panel,
  Resource,
  Row,
  Stack,
  StatusFlag,
  Text,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import {
  refreshAccessTokens,
  revokeAccessToken,
  useAccessTokens,
  useTokenScopes,
} from "../data";
import { IssueTokenDialog } from "../components/IssueTokenDialog";
import { NewTokenDialog } from "../components/NewTokenDialog";
import type { AccessToken, IssuedAccessToken } from "../model";

/** The tokens the operator issues so a client can call this API. */
export function AccessTokensScreen(): JSX.Element {
  const tokens = useAccessTokens();
  const scopes = createSettled(useTokenScopes());

  const [issuing, setIssuing] = createSignal(false);
  const [revealed, setRevealed] = createSignal<IssuedAccessToken | null>(null);

  const revoke = (token: AccessToken) =>
    confirmThen({
      title: `Revoke "${token.label}"?`,
      detail:
        "Any client still presenting this token is refused from its next request. Revoking cannot be undone; issue a new token instead.",
      confirmLabel: "Revoke",
      tone: "alert",
      run: () => revokeAccessToken(token.id),
      success: `${token.label} revoked`,
      failure: (err) => `Couldn't revoke the token. ${errorText(err)}`,
    });

  /** The scope's declared label, or its id until the catalog lands. */
  const scopeLabel = (id: string) =>
    scopes.value()?.find((scope) => scope.id === id)?.label ?? id;

  return (
    <Stack gap={6}>
      <SettingsPageHeader
        section="access-tokens"
        actions={
          <Button
            variant="primary"
            size="sm"
            leading="key"
            onClick={() => setIssuing(true)}
          >
            Issue token
          </Button>
        }
      />

      <Panel label="Issued tokens" flush>
        <Resource
          data={tokens}
          errorMessage="Couldn't read the access tokens"
          onRetry={refreshAccessTokens}
          loading={
            <div class="p-3">
              <LoadingText />
            </div>
          }
          isEmpty={(rows) => rows.length === 0}
          empty={
            <EmptyState
              message="No tokens issued"
              hint="Issue one to let a script, CLI, or automation reach this API without your password."
              icon="key"
            />
          }
        >
          {(rows) => (
            <For each={rows()}>
              {(token) => (
                <Row
                  align="center"
                  justify="between"
                  gap={3}
                  class="flex-wrap px-3 py-3"
                >
                  <Stack gap={1} class="min-w-0 flex-1 basis-60">
                    <Row gap={2} align="center">
                      <Text variant="label" tone="bright">
                        {token.label}
                      </Text>
                      <Show
                        when={token.revokedAt}
                        fallback={
                          <StatusFlag status="nominal">Active</StatusFlag>
                        }
                      >
                        <StatusFlag status="alert">Revoked</StatusFlag>
                      </Show>
                    </Row>
                    <Text variant="micro" tone="dim">
                      {token.prefix} · {token.scopes.map(scopeLabel).join(", ")}
                    </Text>
                    <Text variant="micro" tone="dim">
                      Issued {shortDate(token.createdAt)} ·{" "}
                      {token.lastUsedAt
                        ? `Last used ${relativeTime(token.lastUsedAt)}`
                        : "Never used"}
                    </Text>
                  </Stack>
                  <Show when={!token.revokedAt}>
                    <Button
                      variant="ghost"
                      size="sm"
                      leading="trash"
                      class="shrink-0"
                      onClick={() => void revoke(token)}
                    >
                      Revoke
                    </Button>
                  </Show>
                </Row>
              )}
            </For>
          )}
        </Resource>
      </Panel>

      <IssueTokenDialog
        open={issuing()}
        onClose={() => setIssuing(false)}
        onIssued={(token) => {
          setIssuing(false);
          setRevealed(token);
        }}
      />
      <NewTokenDialog token={revealed()} onDone={() => setRevealed(null)} />
    </Stack>
  );
}
