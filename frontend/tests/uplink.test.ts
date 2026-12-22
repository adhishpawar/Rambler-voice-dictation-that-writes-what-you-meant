import assert from "node:assert/strict";
import { test } from "node:test";
import { Uplink } from "../src/uplink.ts";

const frame = (v = 1) => new Int16Array(480).fill(v).buffer;
const head = (b: ArrayBuffer) => {
  const v = new DataView(b);
  return { kind: v.getUint8(0), seq: v.getUint32(1, true), at: v.getUint32(5, true), bytes: b.byteLength - 9 };
};
const fill = (u: Uplink, packets: number, from = 0) => {
  for (let i = 0; i < packets * 3; i++) u.push(frame(), from + 30 * i);
};
const seqs = (u: Uplink) => u.unsent().map((b) => head(b).seq);

test("three frames make one packet with a little-endian header", () => {
  const u = new Uplink(5);
  u.push(frame(1), 1000); u.push(frame(2), 1030);
  assert.equal(u.unsent().length, 0);
  u.push(frame(258), 1060);
  const [p] = u.unsent();
  assert.deepEqual(head(p), { kind: 1, seq: 0, at: 1000, bytes: 2880 });
  assert.deepEqual([...new Uint8Array(p).slice(-2)], [2, 1]);
  assert.equal(u.unsent().length, 0);                     // each packet is handed out once
});

test("pause sends a partly filled packet first", () => {
  const u = new Uplink(5);
  u.push(frame(), 0); u.pause();
  assert.deepEqual(u.unsent().map(head), [{ kind: 1, seq: 0, at: 0, bytes: 960 }, { kind: 0, seq: 1, at: 30, bytes: 0 }]);
  u.pause();
  assert.equal(u.unsent().length, 0);                     // already paused
});

test("the oldest speech goes when 60 s are waiting, and the numbers show it", () => {
  const u = new Uplink(5);
  fill(u, 700);
  const got = seqs(u);
  assert.equal(got.length, 667); assert.equal(got[0], 33); assert.equal(got.at(-1), 699);
});

test("resume sends again from the wanted packet", () => {
  const u = new Uplink(5);
  fill(u, 10); u.unsent(); u.acked(7, 4);
  u.resume(5);
  assert.deepEqual(seqs(u), [5, 6, 7, 8, 9]);
});

test("resume after a server restart may go back to unsaved packets, not further", () => {
  const u = new Uplink(5);
  fill(u, 10); u.unsent(); u.acked(9, 6);
  u.resume(2);
  assert.deepEqual(seqs(u), [7, 8, 9]);
});

test("received but unsaved audio is limited too, without counting as behind", () => {
  const u = new Uplink(5);
  for (let i = 0; i < 700; i++) { fill(u, 1, 90 * i); u.unsent(); u.acked(i, -1); }
  assert.equal(u.behindSeconds, 0);
  u.resume(0);
  assert.equal(seqs(u).length, 667);
});

test("behindSeconds counts what the server does not have", () => {
  const u = new Uplink(5);
  fill(u, 100); u.unsent(); u.acked(-1, -1);
  assert.equal(Math.round(u.behindSeconds), 9);
  u.acked(99, 50);
  assert.equal(u.behindSeconds, 0);
});
