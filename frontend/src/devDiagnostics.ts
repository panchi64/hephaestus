import { installDiagnosticsBridge } from "@solidjs/diagnostics/browser";
import { OBSERVE } from "solid-js";

/** Records every Solid diagnostic from boot on; the boot smoke test reads them with
 *  `__SOLID_DIAGNOSTICS__.end()`. Each one's stack also goes to
 *  `__SOLID_DIAGNOSTIC_STACKS__`, since many carry no owner path to find them by.
 *  Needs Solid's development build. */
export function captureSolidDiagnostics(): void {
  installDiagnosticsBridge().begin({ attribution: false });
  const stacks: { code: string; stack: string }[] = [];
  Object.assign(globalThis, { __SOLID_DIAGNOSTIC_STACKS__: stacks });
  OBSERVE?.diagnostics.subscribe((event) => {
    stacks.push({ code: event.code, stack: new Error().stack ?? "" });
  });
}
