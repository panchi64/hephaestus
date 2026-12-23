import { afterEach, describe, expect, it, spyOn } from "bun:test";
import { toast } from "~/ui";
import { switchWithToast } from "./actions";

const error = spyOn(toast, "error").mockImplementation(() => 0);
const success = spyOn(toast, "success").mockImplementation(() => 0);

afterEach(() => {
  error.mockClear();
  success.mockClear();
});

const refused = { status: 409, detail: "In use" };

describe("switchWithToast", () => {
  it("is silent for a toggle that worked", async () => {
    const calls: boolean[] = [];
    const run = async (on: boolean) => void calls.push(on);
    expect(await switchWithToast({ run, on: true, failure: "No" })).toBe(true);
    expect(calls).toEqual([true]);
    expect(success).not.toHaveBeenCalled();
  });

  it("offers an Undo that switches back and reports its own failure", async () => {
    const calls: boolean[] = [];
    const run = async (on: boolean) => {
      calls.push(on);
      if (!on) throw refused;
    };
    await switchWithToast({ run, on: true, failure: "No", done: "Done" });
    const action = success.mock.calls[0]?.[1]?.action;
    expect(action?.label).toBe("Undo");
    action?.onClick();
    await Promise.resolve();
    await Promise.resolve();
    expect(calls).toEqual([true, false]);
    expect(error).toHaveBeenCalledWith("Couldn't undo: In use");
  });

  it("gives the backend's reason, and no success, when it fails", async () => {
    const run = () => Promise.reject(refused);
    const failure = `Couldn't publish "x"`;
    expect(
      await switchWithToast({ run, on: true, failure, done: "Done" }),
    ).toBe(false);
    expect(error).toHaveBeenCalledWith(`Couldn't publish "x": In use`);
    expect(success).not.toHaveBeenCalled();
  });
});
