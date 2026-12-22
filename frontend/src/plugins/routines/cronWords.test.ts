import { describe, expect, it } from "bun:test";
import { cronWords } from "./cronWords";

function says(cases: Record<string, string | null>): void {
  for (const [cron, words] of Object.entries(cases)) {
    expect([cron, cronWords(cron)]).toEqual([cron, words]);
  }
}

describe("cronWords", () => {
  it("names clock times and the days they fall on", () => {
    says({
      "0 8 * * *": "Every day at 8:00 AM",
      "0 9 * * 1": "Mondays at 9:00 AM",
      "30 18 * * 1-5": "Weekdays at 6:30 PM",
      "0 0 * * 6,0": "Weekends at 12:00 AM",
      "0 12 * * 1,3,5": "Mondays, Wednesdays and Fridays at 12:00 PM",
      "0 9,17 * * *": "Every day at 9:00 AM and 5:00 PM",
      "0,30 9 * * 2": "Tuesdays at 9:00 AM and 9:30 AM",
      "0 9 * * 1-5/2": "Mondays, Wednesdays and Fridays at 9:00 AM",
    });
  });

  it("reads Sunday as both 0 and 7", () => {
    says({
      "0 9 * * 0": "Sundays at 9:00 AM",
      "0 9 * * 7": "Sundays at 9:00 AM",
      "0 9 * * 5-7": "Fridays, Saturdays and Sundays at 9:00 AM",
      "0 9 * * 0-7": "Every day at 9:00 AM",
    });
  });

  it("reads repeating minutes and hours", () => {
    says({
      "* * * * *": "Every minute",
      "*/15 * * * *": "Every 15 minutes",
      "0,30 * * * *": "Every 30 minutes",
      "0 * * * *": "Every hour",
      "5 * * * *": "Every hour at 5 minutes past",
      "0 */6 * * *": "Every 6 hours",
      "15 */2 * * *": "Every 2 hours at 15 minutes past",
      "*/15 9-17 * * 1-5":
        "Every 15 minutes from 9:00 AM to 5:45 PM on weekdays",
      "0 9-17 * * *": "Every hour from 9:00 AM to 5:00 PM",
      "*/10 * * * 1": "Every 10 minutes on Mondays",
    });
  });

  it("reads days of the month and months", () => {
    says({
      "0 9 1 * *": "On the 1st of the month at 9:00 AM",
      "0 9 2,23 * *": "On the 2nd and 23rd of the month at 9:00 AM",
      "0 9 11-13 * *": "On the 11th to 13th of the month at 9:00 AM",
      "0 9 1 1 *": "On the 1st of the month at 9:00 AM, in January",
      "0 9 * 3-5 *": "Every day at 9:00 AM, from March to May",
      "0 9 * 1,7 1": "Mondays at 9:00 AM, in January and July",
    });
  });

  it("joins the two day fields with 'and', as either one fires", () => {
    says({
      "0 9 1 * 1": "On the 1st of the month and on Mondays at 9:00 AM",
      "0 9 1-31 * 1": "Every day at 9:00 AM",
    });
  });

  it("gives up rather than guess", () => {
    const cron = [
      "*/7 * * * *",
      "0 */5 * * *",
      "0 9 */2 * *",
      "0 9 */2 * 1",
      "0 9 * * mon",
      "0 9 ? * *",
      "0 9 L * *",
      "0 9 * * 5-1",
      "0 9 * * 1-1",
      "0 9 * * 1-1/2",
      "0 9 * * 1,3-3",
      "5-5 * * * *",
      "0 9-9 * * *",
      "0 9 1-1 * *",
      "0 9 * 3-3 *",
      "0/15 * * * *",
      "0,7,9 */5 * * *",
      "0 9 31 2 *",
      "0 25 * * *",
      "0 9 * * * *",
      "not a cron",
    ];
    says(Object.fromEntries(cron.map((c) => [c, null])));
  });
});
