import { describe, expect, it } from "vitest";
import { twice } from "./math";

describe("twice", () => {
  it("preserves zero", () => expect(twice(0)).toBe(0));
  it("handles negative values", async () => {
    const n = await Promise.resolve(-4);
    expect(twice(n)).toBe(-8);
  });
});
