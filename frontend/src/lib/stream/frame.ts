export interface Frame<T> {
  /** What its `event:` line names, if it has one. */
  event: string | undefined;
  data: T;
}

/** The value of a field's line, or undefined for a comment or another field's line. */
const valueOf = (field: string, line: string): string | undefined =>
  line.startsWith(`${field}:`)
    ? line.slice(field.length + 1).replace(/^ /, "")
    : undefined;

/** A Server-Sent Events frame (the lines between blank lines) with its JSON decoded, or null
 *  for a keepalive comment or a malformed one. */
export function parseFrame<T>(frame: string): Frame<T> | null {
  const data: string[] = [];
  let event: string | undefined;
  for (const line of frame.split("\n")) {
    const said = valueOf("data", line);
    if (said !== undefined) data.push(said);
    event = valueOf("event", line) ?? event;
  }
  if (data.length === 0) return null;
  try {
    const value = JSON.parse(data.join("\n")) as T | null;
    return value === null ? null : { event, data: value };
  } catch {
    return null;
  }
}

/** Splits the bytes of one connection into frames, with their line ends as `\n`. Each call
 *  takes the next chunk and returns the frames it completes. */
export function createFrameSplitter(): (chunk: Uint8Array) => string[] {
  const decoder = new TextDecoder();
  let rest = "";
  return (chunk) => {
    const text = rest + decoder.decode(chunk, { stream: true });
    // A trailing `\r` can be half of a `\r\n` that the next chunk completes.
    const held = text.endsWith("\r") ? "\r" : "";
    const frames = text
      .slice(0, text.length - held.length)
      .replaceAll("\r\n", "\n")
      .split("\n\n");
    rest = (frames.pop() ?? "") + held;
    return frames;
  };
}
