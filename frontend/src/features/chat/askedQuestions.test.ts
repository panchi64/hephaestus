import { describe, expect, test } from "bun:test";
import { startedTool, toolOutcome } from "./data/messages";

const ASK = "ask_user_question";
const args = {
  narration: "Settling where the data goes.",
  questions: [
    {
      header: "Database",
      question: "Which database?",
      options: [
        { label: "Postgres", description: "A server" },
        { label: "SQLite" },
      ],
    },
    { header: "Region", question: "Which region?", options: [] },
  ],
};

describe("a question's row in the transcript", () => {
  test("says what was asked, never the call's JSON", () => {
    const tool = startedTool("t1", ASK, args);
    expect(tool.detail).toBe("Which database? Which region?");
    expect(tool.args).toBe("Which database? Postgres / SQLite\nWhich region?");
  });

  test("says what was answered, never the result's JSON", () => {
    const outcome = toolOutcome(ASK, {
      Database: ["Postgres", "They added: the small one"],
      Region: ["EU"],
    });
    expect(outcome.result).toBe(
      "Database: Postgres, They added: the small one\nRegion: EU",
    );
  });

  test("keeps a refusal's own text", () => {
    expect(toolOutcome(ASK, "nobody is here to answer").result).toBe(
      "nobody is here to answer",
    );
  });

  test("a malformed call shows no brackets either", () => {
    const tool = startedTool("t1", ASK, {
      questions: ["Which?", { options: 3 }],
    });
    expect(tool.args).toBe("");
    expect(tool.detail).toBeUndefined();
  });
});
