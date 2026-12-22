import { Errored, Loading, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  EmptyState,
  ErrorState,
  LoadingText,
  Stack,
  errorText,
  type IconName,
} from "~/ui";

/** The loading, failed and not-found arms of a read view, each with a way back. */
export function LibraryDetailResource<T>(props: {
  /** Resolves `undefined` for an unknown id. */
  data: Accessor<T | undefined>;
  /** Singular and plural, as the copy names them. */
  noun: string;
  nouns: string;
  icon: IconName;
  onBack: () => void;
  onRetry: () => void;
  children: (item: Accessor<T>) => JSX.Element;
}): JSX.Element {
  const back = (): JSX.Element => (
    <Button
      variant="default"
      leading="chevron-left"
      class="self-start"
      onClick={props.onBack}
    >
      Back to {props.nouns}
    </Button>
  );
  return (
    <Errored
      fallback={(err, reset) => (
        <Stack gap={4}>
          {back()}
          <ErrorState
            message={`Couldn't load this ${props.noun}`}
            hint={errorText(err())}
            onRetry={() => {
              props.onRetry();
              reset();
            }}
          />
        </Stack>
      )}
    >
      <Loading fallback={<LoadingText label={`Loading ${props.noun}`} />}>
        <Show
          when={props.data()}
          fallback={
            <EmptyState
              icon={props.icon}
              message={`That ${props.noun} wasn't found`}
              hint="It may have been deleted."
              action={back()}
            />
          }
        >
          {(item) => props.children(item as Accessor<T>)}
        </Show>
      </Loading>
    </Errored>
  );
}
