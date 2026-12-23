import { errorText } from "~/ui";

/** A failed act as a toast says it: `couldnt("rename the thread", err)` reads "Couldn't
 *  rename the thread. <reason>". */
export const couldnt = (act: string, err: unknown): string =>
  `Couldn't ${act}. ${errorText(err)}`;
