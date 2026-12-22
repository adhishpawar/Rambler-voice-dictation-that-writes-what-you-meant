import assert from "node:assert/strict";
import { beforeEach, mock, test } from "node:test";
import { Connection } from "../src/connection.ts";
import { Uplink } from "../src/uplink.ts";

/** A browser socket driven by the test. Closing it never reports back, like one whose network is gone. */
class FakeSocket {
  static OPEN = 1;
  static all: FakeSocket[] = [];
  readyState = 0;
  sent: (string | ArrayBuffer)[] = [];
  onopen = () => {};
  onmessage = (_: { data: string }) => {};
  onclose = (_: { code: number }) => {};
  constructor() { FakeSocket.all.push(this); }
  send(m: string | ArrayBuffer) { this.sent.push(m); }
  close() { this.readyState = 2; }

  say(m: object) { this.onmessage({ data: JSON.stringify(m) }); }
  json(type: string) { return this.sent.filter((m) => typeof m === "string").map((m) => JSON.parse(m as string)).filter((m) => m.type === type); }
  welcome(next_audio = 0) {
    this.readyState = 1;
    this.onopen();
    for (let i = 0; i < 5; i++) this.say({ type: "pong", t: this.json("ping").at(-1).t, server_ms: 1_000_000 + now });
    assert.equal(this.json("hello").length, 1);
    this.say({ type: "welcome", next_audio, last_event: 3 });
  }
}

let now = 0;
let codes: (number | undefined)[] = [];
const last = () => FakeSocket.all.at(-1)!;
const pass = (s: number) => { for (let i = 0; i < s; i++) { now += 1000; mock.timers.tick(1000); } };
const speak = (u: Uplink, packets = 1) => { for (let i = 0; i < 3 * packets; i++) u.push(new Int16Array(480).buffer, now); };
function connect() {
  const uplink = new Uplink(7);
  const c = new Connection(1, "token", uplink, () => {}, (code) => codes.push(code));
  last().welcome();
  codes = [];
  return { c, uplink };
}

beforeEach(() => {
  mock.timers.reset();
  mock.timers.enable({ apis: ["setTimeout", "setInterval"] });
  now = 0; codes = []; FakeSocket.all = [];
  Object.assign(globalThis, { WebSocket: FakeSocket, location: { protocol: "http:", host: "x" }, window: globalThis });
  mock.method(performance, "now", () => now);
});

test("audio goes out after the welcome and again after a reconnect", () => {
  const { c, uplink } = connect();
  speak(uplink, 4); c.flush();
  assert.equal(last().sent.filter((m) => typeof m !== "string").length, 4);
  last().onclose({ code: 1006 });
  assert.equal(c.online, false);
  pass(1);
  assert.equal(FakeSocket.all.length, 2);
  last().welcome(2);
  assert.equal(last().sent.filter((m) => typeof m !== "string").length, 2);
  assert.equal(last().json("hello")[0].last_event, 3);
});

test("no answer while speech is waiting: connects again without waiting for the old socket", () => {
  const { c, uplink } = connect();
  const old = last();
  speak(uplink); c.flush();
  pass(8);
  assert.equal(FakeSocket.all.length, 2);
  assert.equal(c.online, false);
  last().welcome();
  codes = [];
  old.onclose({ code: 1006 });                            // reported much later
  old.say({ type: "ended" });
  assert.deepEqual([c.online, codes], [true, []]);
});

test("a quiet connection stays while nothing is waiting", () => {
  connect();
  for (let i = 0; i < 4; i++) { pass(30); last().say({ type: "pong", t: now * 1000, server_ms: 1_000_000 + now }); }
  assert.equal(FakeSocket.all.length, 1);
});

test("a connection attempt that hangs is given up", () => {
  new Connection(1, "token", new Uplink(7), () => {}, () => {});
  pass(12);
  assert.equal(FakeSocket.all.length, 2);
});

test("a slow hello or an ending session is tried again, a refused token is not", () => {
  for (const code of [4408, 1013]) {
    connect();
    const n = FakeSocket.all.length;
    last().onclose({ code });
    assert.deepEqual(codes, [undefined]);
    pass(1);
    assert.equal(FakeSocket.all.length, n + 1);
  }
  connect();
  const n = FakeSocket.all.length;
  last().onclose({ code: 4401 });
  assert.deepEqual(codes, [4401]);
  pass(3);
});

test("the clock is measured afresh on every connection", () => {
  connect();
  last().onclose({ code: 1006 });
  pass(1);
  const ws = last();
  ws.readyState = 1; ws.onopen();
  for (let i = 0; i < 5; i++) ws.say({ type: "pong", t: now * 1000, server_ms: 1_300_000 + now });
  assert.equal(ws.json("hello")[0].origin_ms, 1_300_000);
});
