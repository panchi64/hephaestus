/**
 * The policy an agent-written HTML page runs under when the app frames it from a blob.
 * A blob document inherits the app's own policy, which only limits framing, so without
 * this a page could send what it shows to any host. It runs its own scripts and styles
 * and reaches nothing: no requests, forms, frames or base rewrites.
 */
export const VIEW_POLICY =
  "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob: data:; " +
  "style-src 'unsafe-inline' blob: data:; img-src blob: data:; font-src blob: data:; " +
  "media-src blob: data:; connect-src 'none'; form-action 'none'; frame-src 'none'; " +
  "base-uri 'none'";

const DOCTYPE = /^\s*<!doctype[^>]*>/i;

/** `html` with {@link VIEW_POLICY} as its first element, after any doctype so the page
 *  keeps standards mode. A policy from a meta tag binds everything parsed after it, and
 *  removing the tag later doesn't lift it. */
export function sealHtml(html: string): string {
  const meta = `<meta http-equiv="Content-Security-Policy" content="${VIEW_POLICY}">`;
  const doctype = DOCTYPE.exec(html)?.[0] ?? "";
  return `${doctype}${meta}${html.slice(doctype.length)}`;
}

export function isHtml(blob: Blob): boolean {
  const type = blob.type.toLowerCase();
  return type.startsWith("text/html") || type.startsWith("application/xhtml");
}
