import { test, expect } from "bun:test";
import { twice } from "./math";

test("twice", () => expect(twice(3)).toBe(6));
