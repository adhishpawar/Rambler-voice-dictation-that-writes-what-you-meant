// The live connection to a shared session: clock, resume, audio, reconnecting.
import type { Person } from "./api";
import type { ChatMessage } from "./chat";
import { ServerClock } from "./clock.ts";
import type { Uplink } from "./uplink";

export interface PersonState extends Person { state: "speaking" | "listening" | "silent" | "muted" | "offline"; delay_s: number }
export type RoomMsg =
  | { type: "welcome"; me: { id: number; name: string; is_host: boolean }; room: { id: number; title: string; code: string; started_at: number };
      next_audio: number; last_event: number; everyone: Person[]; events?: (ChatMessage & { seq: number })[]; messages?: ChatMessage[] }
  | (ChatMessage & { type: "message"; seq: number })
  | { type: "partial"; id: number; text: string }
  | { type: "people"; people: PersonState[] }
  | { type: "ack"; received: number; saved: number }
  | { type: "pong"; t: number; server_ms: number }
  | { type: "problem"; code: string; title: string; hint: string; blocking: boolean }
  | { type: "error"; detail: string }
  | { type: "ended" };

const RETRY_S = [1, 2, 4, 5];
const PINGS = 5, PING_EVERY_MS = 30_000;
/** Closed for good: wrong token, wrong origin, no such session, opened elsewhere, session full. */
/** Without an answer for this long the socket is dead, whatever the browser says: it can take minutes to notice. */
const CONNECT_MS = 10_000, WAITING_MS = 6000, QUIET_MS = 75_000;
const FINAL = [1000, 4401, 4403, 4404, 4409, 4410];

export class Connection {
  online = false;
  private ws: WebSocket | null = null;
  private clock = new ServerClock();
  private lastEvent: number | null = null;
  private tries = 0;
  private pinger: number | undefined;
  private watchdog: number | undefined;
  private heardAt = 0;
  private waitingSince: number | null = null;      // speech the server has not confirmed
  private greeted = false;

  private roomId: number;
  private token: string;
  private uplink: Uplink;
  private onMessage: (m: RoomMsg) => void;
  private onChange: (closeCode?: number) => void;

  constructor(roomId: number, token: string, uplink: Uplink, onMessage: (m: RoomMsg) => void,
              onChange: (closeCode?: number) => void) {
    [this.roomId, this.token, this.uplink, this.onMessage, this.onChange] = [roomId, token, uplink, onMessage, onChange];
    this.open();
  }

  send(msg: Record<string, unknown>) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  /** Send whatever audio is waiting. While offline it stays in the buffer. */
  flush() {
    if (this.online) for (const p of this.uplink.unsent()) this.ws!.send(p);
  }

  private open() {
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/rooms/${this.roomId}/ws`);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    this.greeted = false;
    this.pongs = 0;
    this.clock = new ServerClock();
    this.heardAt = performance.now();
    this.waitingSince = null;
    this.watchdog = window.setInterval(() => this.check(), 1000);
    ws.onopen = () => this.ping();
    ws.onmessage = (e) => { if (ws === this.ws) this.receive(JSON.parse(e.data as string) as RoomMsg); };
    ws.onclose = (e) => {
      if (ws === this.ws) this.lost(FINAL.includes(e.code) && (e.code !== 1000 || this.greeted) ? e.code : undefined);
    };
  }

  /** With a code the connection is over for good, otherwise it is opened again. */
  private lost(code?: number) {
    this.ws = null;
    this.online = false;
    clearInterval(this.pinger);
    clearInterval(this.watchdog);
    if (code === undefined) setTimeout(() => this.open(), 1000 * RETRY_S[Math.min(this.tries++, RETRY_S.length - 1)]);
    this.onChange(code);
  }

  private check() {
    const now = performance.now();
    this.waitingSince = this.uplink.behindSeconds > 0 ? this.waitingSince ?? now : null;
    const dead = !this.online ? now - this.heardAt >= CONNECT_MS
      : this.waitingSince !== null ? now - Math.max(this.heardAt, this.waitingSince) >= WAITING_MS
      : now - this.heardAt >= QUIET_MS;
    if (!dead) return;
    const ws = this.ws;
    this.lost();                                      // first, so that the old socket is not listened to any more
    ws?.close();
  }

  private ping() { this.send({ type: "ping", t: Math.round(performance.now() * 1000) }); }

  private pongs = 0;
  private receive(m: RoomMsg) {
    this.heardAt = performance.now();
    if (m.type === "pong") {
      this.clock.sample(m.t / 1000, m.server_ms, performance.now());
      if (this.greeted) this.send({ type: "clock", origin_ms: this.origin });
      else if (++this.pongs < PINGS) this.ping();       // measured before any audio can delay the answers
      else {
        this.greeted = true;
        this.send({ type: "hello", token: this.token, stream: this.uplink.stream, last_event: this.lastEvent, origin_ms: this.origin });
      }
      return;
    }
    if (m.type === "welcome") {
      this.lastEvent = m.last_event;
      this.uplink.resume(m.next_audio);
      this.online = true;
      this.tries = 0;
      this.pinger = window.setInterval(() => this.ping(), PING_EVERY_MS);
      this.onMessage(m);
      this.flush();
      this.onChange();
      return;
    }
    if (m.type === "message") this.lastEvent = Math.max(this.lastEvent ?? 0, m.seq);
    if (m.type === "ack") this.uplink.acked(m.received, m.saved);
    this.onMessage(m);
  }

  /** UTC ms at performance.now() === 0, which is where capture times count from. */
  private get origin() { return Math.round(this.clock.offset ?? Date.now() - performance.now()); }
}
