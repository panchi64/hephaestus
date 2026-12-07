import { render } from "@solidjs/web";
import { DEV } from "~/lib/config";
import App from "./app";

if (DEV) (await import("./devDiagnostics")).captureSolidDiagnostics();

render(() => <App />, document.getElementById("app")!);
