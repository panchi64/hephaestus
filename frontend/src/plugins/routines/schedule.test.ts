import { describe, expect, it } from "bun:test";
import {
  agentFromValue,
  agentLabel,
  agentOptions,
  browserTimezone,
  humanizeSchedule,
  isDraft,
  secondsToValueUnit,
} from "./schedule";

describe("humanizeSchedule", () => {
  const cron = (cron: string, timezone: string, local = "Europe/Paris") =>
    humanizeSchedule({ type: "cron", cron, timezone }, local);

  it("names a cron's zone only when it isn't the browser's", () => {
    expect(cron("0 8 * * *", "Europe/Paris")).toBe("Every day at 8:00 AM");
    expect(cron("0 8 * * *", "Asia/Tokyo")).toBe(
      "Every day at 8:00 AM (Asia/Tokyo)",
    );
    expect(cron("0 8 * * *", "Etc/UTC", "UTC")).toBe("Every day at 8:00 AM");
    expect(cron("0 8 * * *", "")).toBe("Every day at 8:00 AM");
  });

  it("shows a cron it can't word as written", () => {
    expect(cron("*/7 * * * *", "Asia/Tokyo")).toBe("*/7 * * * * (Asia/Tokyo)");
  });

  it("words intervals, webhooks and one-off times", () => {
    const every = (everySeconds: number) =>
      humanizeSchedule({ type: "interval", everySeconds, timezone: "UTC" });
    expect(every(7200)).toBe("Every 2 hours");
    expect(every(3600)).toBe("Every hour");
    expect(humanizeSchedule({ type: "webhook", timezone: "UTC" })).toBe(
      "When its webhook is called",
    );
    expect(
      humanizeSchedule({
        type: "once",
        runAt: "2026-12-22T09:00:00",
        timezone: "UTC",
      }),
    ).toStartWith("Once on Dec 2");
  });
});

describe("secondsToValueUnit", () => {
  it("picks the largest whole unit", () => {
    expect(secondsToValueUnit(86400)).toEqual({ value: "1", unit: "days" });
    expect(secondsToValueUnit(90)).toEqual({ value: "90", unit: "seconds" });
  });
});

describe("agent helpers", () => {
  it("labels null as the default agent", () => {
    expect(agentLabel(null)).toBe("Default agent");
    expect(agentLabel("reviewer")).toBe("reviewer");
  });

  it("lists the default agent first", () => {
    expect(agentOptions(["a", "b"], null)).toEqual([
      { value: "", label: "Default agent" },
      { value: "a", label: "a" },
      { value: "b", label: "b" },
    ]);
  });

  it("keeps a current agent that is no longer listed", () => {
    expect(agentOptions(["a"], "gone").map((o) => o.value)).toEqual([
      "",
      "a",
      "gone",
    ]);
  });

  it("maps the picker value back to null for the default", () => {
    expect(agentFromValue("")).toBeNull();
    expect(agentFromValue("a")).toBe("a");
  });
});

describe("isDraft", () => {
  it("is true until approved", () => {
    expect(isDraft({ approved: false })).toBe(true);
    expect(isDraft({ approved: true })).toBe(false);
  });
});

describe("browserTimezone", () => {
  it("returns an IANA zone name", () => {
    expect(browserTimezone().length).toBeGreaterThan(0);
  });
});
