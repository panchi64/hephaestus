import { toast } from "~/ui";
import { failureText } from "./model";

/** Flips an on/off state at once, with a toast if it fails. `done` adds a success
 *  toast offering Undo; a toggle on screen leaves it out. */
export async function switchWithToast(opts: {
  run: (on: boolean) => Promise<unknown>;
  on: boolean;
  failure: string;
  done?: string;
}): Promise<boolean> {
  try {
    await opts.run(opts.on);
  } catch (err) {
    toast.error(failureText(opts.failure, err));
    return false;
  }
  if (opts.done) {
    toast.success(opts.done, {
      action: {
        label: "Undo",
        onClick: () => {
          opts
            .run(!opts.on)
            .catch((err: unknown) =>
              toast.error(failureText("Couldn't undo", err)),
            );
        },
        outlivesLock: true,
      },
    });
  }
  return true;
}
