import assert from "node:assert/strict";
import { test } from "node:test";
import { ServerClock } from "../src/clock.ts";

test("offset is the server time minus the middle of the round trip", () => {
  const c = new ServerClock();
  assert.equal(c.offset, null);
  c.sample(100, 1_000_150, 200);
  assert.equal(c.offset, 1_000_000);
});

test("the shortest round trip wins", () => {
  const c = new ServerClock();
  c.sample(0, 5010, 20); c.sample(100, 7900, 3100);
  assert.equal(c.offset, 5000);
  c.sample(200, 5215, 210);
  assert.equal(c.offset, 5010);
});

test("only the last 10 samples count", () => {
  const c = new ServerClock();
  c.sample(0, 1, 1);
  for (let i = 0; i < 10; i++) c.sample(0, 7050, 100);
  assert.equal(c.offset, 7000);
});

test("after the device slept, samples from before do not count", () => {
  const c = new ServerClock();
  c.sample(0, 1_000_005, 10);
  c.sample(1000, 1_301_040, 1080);                       // the local clock stood still for five minutes
  assert.equal(c.offset, 1_300_000);
});
