import { confirm, type ConfirmOptions } from "./confirmState";
import { toast } from "./Toast";

export interface ConfirmThenOptions extends ConfirmOptions {
  /** The confirmed action. */
  run: () => Promise<unknown>;
  /** Toast shown when `run` resolves; none when omitted. */
  success?: string;
  /** Toast shown when `run` rejects; a function receives the error, so the toast can
   *  relay the backend's reason. */
  failure: string | ((err: unknown) => string);
}

/** Asks, runs the action on a yes, and reports the outcome as a toast. Resolves whether
 *  the action ran and succeeded. */
export async function confirmThen(opts: ConfirmThenOptions): Promise<boolean> {
  if (!(await confirm(opts))) return false;
  try {
    await opts.run();
  } catch (err) {
    toast.error(
      typeof opts.failure === "string" ? opts.failure : opts.failure(err),
    );
    return false;
  }
  if (opts.success) toast.success(opts.success);
  return true;
}
