import { describe, expect, test } from "bun:test";
import mermaid from "mermaid";
import {
  diagramMermaidConfig,
  diagramThemeCss,
  labelMeasurer,
  readDiagramTheme,
} from "./mermaidTheme";

const DIAGRAMS = [
  'flowchart LR\n  subgraph S["Region"]\n  A["Start"] --> B["Check"]\n  end\n  B -->|"yes"| C["Done"]',
  "sequenceDiagram\n  A->>B: call\n  Note over A,B: shared\n  loop each\n  B-->>A: ok\n  end",
  "stateDiagram-v2\n  [*] --> Idle\n  Idle --> Run: go",
  "classDiagram\n  class Repo { +find(id) }\n  Repo <|-- Sql : is",
  "erDiagram\n  USER ||--o{ POST : writes\n  USER { string id }",
];

async function drawn(): Promise<string> {
  mermaid.initialize(diagramMermaidConfig(readDiagramTheme()));
  const svgs: string[] = [];
  for (const [i, source] of DIAGRAMS.entries()) {
    const { svg, warnings } = await mermaid.render(`t-${i}`, source);
    expect(warnings).toEqual([]);
    svgs.push(svg);
  }
  return svgs.join("\n");
}

describe("the diagram sheet against what mermaid draws", () => {
  test("every class it selects is one mermaid still emits", async () => {
    const svg = await drawn();
    const emitted = new Set(
      [...svg.matchAll(/class="([^"]*)"/g)].flatMap((m) => m[1].split(" ")),
    );
    const css = diagramThemeCss(readDiagramTheme(), new Set())
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/\{[^}]*\}/g, " ");
    const selected = new Set(
      [...css.matchAll(/\.([A-Za-z][\w-]*)/g)].map((m) => m[1]),
    );
    // The three emphases come from the diagram's own source; no fixture draws a thick edge.
    for (const own of ["alert", "caution", "focus", "edge-thickness-thick"])
      selected.delete(own);
    expect([...selected].filter((name) => !emitted.has(name))).toEqual([]);
  });

  test("no label is markup the strict XML parse would reject", async () => {
    expect(await drawn()).not.toContain("foreignObject");
  });

  test("a class member fits its box once the sheet tracks it", async () => {
    const { svg } = await mermaid.render(
      "wide",
      "classDiagram\n  class Repository { +findAccountByIdentifier(id) }",
    );
    const box = Number(
      /class="outer-path"[^>]* width="([\d.]+)"/.exec(svg)?.[1],
    );
    const member = labelMeasurer.width(
      "+findAccountByIdentifier(id)",
      { family: "", size: 10, weight: 500 },
      0,
    );
    expect(box).toBeGreaterThan(member);
  });
});
