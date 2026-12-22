import { errorText } from "~/ui";

/** Saves, and closes the form only when that worked. Returns why it failed, else null, so
 *  what was typed stays on screen beside the reason. */
export async function saveThenClose(
  save: () => Promise<unknown>,
  close: () => void,
): Promise<string | null> {
  try {
    await save();
  } catch (err) {
    return errorText(err);
  }
  close();
  return null;
}
