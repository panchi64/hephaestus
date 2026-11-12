/**
 * The policy an agent-written HTML page runs under when the app frames it from a blob.
 * A blob document inherits the app's own policy, which only limits framing, so without
 * this a page could send what it shows to any host. It runs its own scripts and styles,
 * with no requests, forms, frames or base rewrites. WebRTC is blocked only where the
 * browser knows `webrtc` (see the accepted risks in the tools doc).
 */
export const VIEW_POLICY =
  "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob: data:; " +
  "style-src 'unsafe-inline' blob: data:; img-src blob: data:; font-src blob: data:; " +
  "media-src blob: data:; connect-src 'none'; form-action 'none'; frame-src 'none'; " +
  "base-uri 'none'; webrtc 'block'";

/** The type a sealed page is framed as: the policy is an HTML meta tag, which an XML
 *  parser (XHTML) wouldn't treat as one. The charset is pinned because the page's own
 *  `<meta charset>` could otherwise have its bytes, the policy among them, read in an
 *  encoding that hides it; a transport charset outranks one in the document. */
export const SEALED_TYPE = "text/html; charset=utf-8";

const DOCTYPE = /^\s*<!doctype[^>]*>/i;

/** `html` with {@link VIEW_POLICY} as its first element. A page's own doctype becomes a
 *  plain one ahead of it, so the page keeps standards mode and nothing it wrote comes
 *  first. A policy from a meta tag binds everything parsed after it, and removing the
 *  tag later doesn't lift it. */
export function sealHtml(html: string): string {
  const meta = `<meta http-equiv="Content-Security-Policy" content="${VIEW_POLICY}">`;
  const doctype = DOCTYPE.exec(html)?.[0];
  return doctype === undefined
    ? `${meta}${html}`
    : `<!doctype html>${meta}${html.slice(doctype.length)}`;
}

export function isHtml(blob: Blob): boolean {
  const type = blob.type.toLowerCase();
  return type.startsWith("text/html") || type.startsWith("application/xhtml");
}
