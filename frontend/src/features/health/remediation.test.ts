import { describe, expect, test } from "bun:test";
import { setPluginSwitch } from "~/lib/stores/builtinPlugins";
import { openableSection } from "./remediation";

describe("openableSection", () => {
  test("a section on screen opens as named", () => {
    expect(openableSection("web-search")).toBe("web-search");
  });

  test("a switched-off plugin's section opens the plugins list instead", () => {
    setPluginSwitch("discord", false);
    expect(openableSection("discord")).toBe("plugins");
    setPluginSwitch("discord", true);
    expect(openableSection("discord")).toBe("discord");
  });
});
