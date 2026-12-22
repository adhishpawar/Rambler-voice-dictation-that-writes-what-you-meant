import assert from "node:assert/strict";
import { test } from "node:test";
import { Chat } from "../src/chat.ts";

const msg = (id: number, started_at: number, text = "x", status = "clean") => ({
  id, started_at, text, status, participant_id: 1, ended_at: null, raw: text, edited: false, late: false,
}) as Parameters<Chat["apply"]>[0];
const ids = (c: Chat) => c.items.map((m) => m.id);

test("messages stand in the order they were spoken", () => {
  const c = new Chat();
  assert.equal(c.apply(msg(1, 1000)), 0);
  assert.equal(c.apply(msg(2, 3000)), 1);
  assert.equal(c.apply(msg(3, 2000)), 1);
  assert.equal(c.apply(msg(4, 2000)), 2);
  assert.deepEqual(ids(c), [1, 3, 4, 2]);
});

test("a change keeps the place, a removal frees it", () => {
  const c = new Chat();
  c.apply(msg(1, 1000)); c.apply(msg(2, 2000));
  assert.equal(c.apply(msg(1, 1000, "new")), 0);
  assert.equal(c.items[0].text, "new");
  assert.equal(c.apply(msg(1, 1000, "", "removed")), -1);
  assert.deepEqual(ids(c), [2]);
  assert.equal(c.apply(msg(9, 1000, "", "removed")), -1);
});

test("partials only show while the person is speaking", () => {
  const c = new Chat();
  assert.equal(c.partial(1, "he"), -1);
  c.apply(msg(1, 1000, "", "speaking"));
  assert.equal(c.partial(1, "hello"), 0);
  assert.equal(c.items[0].partial, "hello");
  c.apply(msg(1, 1000, "Hello."));
  assert.equal(c.partial(1, "hello wor"), -1);
  assert.equal(c.items[0].partial, undefined);
});
