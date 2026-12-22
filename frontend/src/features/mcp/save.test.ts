import { describe, expect, mock, test } from "bun:test";
import { saveThenClose } from "./save";

describe("saving the sign-in drawer", () => {
  test("a failed save leaves it open and returns the backend's reason", async () => {
    const close = mock(() => {});
    const reason = await saveThenClose(
      () => Promise.reject({ status: 422, detail: "token rejected" }),
      close,
    );
    expect(reason).toBe("token rejected");
    expect(close).not.toHaveBeenCalled();
  });

  test("it closes once the save has succeeded", async () => {
    let saved = false;
    const close = mock(() => expect(saved).toBe(true));
    const reason = await saveThenClose(async () => {
      await Promise.resolve();
      saved = true;
    }, close);
    expect(reason).toBeNull();
    expect(close).toHaveBeenCalledTimes(1);
  });
});
