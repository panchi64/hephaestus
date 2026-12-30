import { createSignal, onSettled, type Accessor } from "solid-js";
import { api } from "~/lib/api";
import { toast } from "~/ui";

/** What `PathInput` calls: open a chooser and resolve to a path (or null when the
 *  operator cancelled). */
export type PathPicker = (opts: {
  mode: "file" | "directory";
  title?: string;
  extensions?: string[] | null;
}) => Promise<string | null>;

interface PickerAvailabilityDTO {
  available: boolean;
  reason?: string | null;
}

/** Whether this host can open a native file/folder dialog. */
async function fetchPickerAvailability(): Promise<PickerAvailabilityDTO> {
  const dto = await api.get<PickerAvailabilityDTO>("/host/file-picker");
  return { available: dto.available, reason: dto.reason ?? null };
}

/** Open a native chooser on the host and return the absolute path, or null when
 *  the operator cancelled. A browser cannot produce a host path, so the backend —
 *  which runs on their machine — opens the dialog and hands the path back. */
async function pickPath(input: {
  mode: "file" | "directory";
  title?: string;
  startDir?: string | null;
  extensions?: string[] | null;
}): Promise<string | null> {
  const dto = await api.post<{ path: string | null }>("/host/file-picker", {
    mode: input.mode,
    title: input.title ?? "Choose",
    start_dir: input.startDir ?? null,
    extensions: input.extensions ?? null,
  });
  return dto.path;
}

/** Opens the chooser. One that can't open (a macOS host with no GUI session advertises
 *  osascript but can't show a dialog) says so, and reads as cancelled. */
const openPicker: PathPicker = async (opts) => {
  try {
    return await pickPath(opts);
  } catch (err) {
    toast.error(
      (err as { detail?: string })?.detail ??
        "Couldn't open a file chooser — type the path instead",
    );
    return null;
  }
};

/** Open the computer's folder window. Null when the operator cancelled; rejects with the
 *  reason when no window could be opened. */
export const chooseFolder = (): Promise<string | null> =>
  pickPath({ mode: "directory", title: "Choose a folder" });

/** Close the window {@link chooseFolder} opened, which then resolves to null. */
export const closeChooser = (): void =>
  void api.del("/host/file-picker").catch(() => undefined);

/**
 * A `PathInput`'s BROWSE handler, or `undefined` when this host has no native
 * chooser — the control hides itself and the typed field carries on working. The
 * availability probe is cheap and answers once per mount.
 */
export function usePathPicker(): Accessor<PathPicker | undefined> {
  // A plain signal rather than an async read: the control renders at once and the
  // BROWSE button joins it when the probe answers, without holding anything up.
  const [available, setAvailable] = createSignal(false);
  onSettled(() => {
    void fetchPickerAvailability().then(
      (a) => setAvailable(a.available),
      () => undefined,
    );
  });
  return () => (available() ? openPicker : undefined);
}
