/** An `ask_user_question` call in words. Its arguments and result are nested JSON, which the
 *  generic tool row would print as it is. */

const ASK_TOOL = "ask_user_question";

export const isAskTool = (name: string): boolean => name === ASK_TOOL;

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const text = (value: unknown): string =>
  typeof value === "string" ? value.trim() : "";

interface Asked {
  question: string;
  options: string[];
}

/** The model wrote these arguments, so a malformed question is dropped. */
function askedIn(args: Record<string, unknown>): Asked[] {
  const listed = Array.isArray(args.questions) ? args.questions : [];
  return listed.filter(isRecord).flatMap((q) => {
    const question = text(q.question) || text(q.header);
    if (!question) return [];
    const options = Array.isArray(q.options) ? q.options : [];
    return [
      {
        question,
        options: options.filter(isRecord).flatMap((o) => text(o.label) || []),
      },
    ];
  });
}

/** What was asked, for the row: `Which database? Which region?` */
export function askedLine(args: Record<string, unknown>): string | undefined {
  return (
    askedIn(args)
      .map((asked) => asked.question)
      .join(" ") || undefined
  );
}

/** What was asked and offered, one question to a line: `Which database? Postgres / SQLite` */
export function askedInFull(args: Record<string, unknown>): string {
  return askedIn(args)
    .map(({ question, options }) =>
      options.length ? `${question} ${options.join(" / ")}` : question,
    )
    .join("\n");
}

/** What was answered, one question to a line: `Database: Postgres`. Undefined for a result
 *  of another shape, such as a refusal's text. */
export function answeredText(result: unknown): string | undefined {
  if (!isRecord(result)) return undefined;
  return (
    Object.entries(result)
      .flatMap(([header, answers]) => {
        const said = Array.isArray(answers)
          ? answers.map(text).filter(Boolean).join(", ")
          : "";
        return said ? [`${header}: ${said}`] : [];
      })
      .join("\n") || undefined
  );
}
