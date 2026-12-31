/** Sets the token a message opens with in the composer's accent (`.heph-tok`, composer.css). */

function span(className: string, text: string): HTMLSpanElement {
  const el = document.createElement("span");
  el.className = className;
  el.textContent = text;
  return el;
}

/** Wraps `token` where the first paragraph under `root` opens with it. Safe to run again on
 *  the same nodes: once wrapped, the paragraph no longer starts with a text node. */
export function markLeadToken(
  root: HTMLElement,
  token: string | undefined,
): void {
  if (!token) return;
  const text = root.querySelector("p:first-child")?.firstChild;
  if (!(text instanceof Text) || !text.data.startsWith(token)) return;
  text.deleteData(0, token.length);
  const cell = span("heph-tok", "");
  cell.dataset.invoked = "";
  cell.append(
    span("heph-tok-sigil", token[0]),
    span("heph-tok-name", token.slice(1)),
  );
  text.before(cell);
}
