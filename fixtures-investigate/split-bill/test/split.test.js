import assert from "node:assert/strict";
import { test } from "node:test";
import { split } from "../src/split.js";

test("an even bill gives equal shares", () => {
  assert.deepEqual(split(900, 3), [300, 300, 300]);
});

test("shares add up to the bill", () => {
  const total = split(500, 3).reduce((sum, share) => sum + share, 0);
  assert.equal(total, 500);
});

test("one person pays everything", () => {
  assert.deepEqual(split(1250, 1), [1250]);
});
