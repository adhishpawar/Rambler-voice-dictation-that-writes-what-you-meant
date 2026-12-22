// The live connection to a shared session: clock, resume, audio, reconnecting.
import type { Person } from "./api";
import type { ChatMessage } from "./chat";
import { ServerClock } from "./clock";
import type { Uplink } from "./uplink";

export interface PersonState extends Person { state: "speaking" | "listening" | "muted" | "offline"; delay_s: number }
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
const FINAL = [1000, 4401, 4403, 4404, 4409, 4410];

export class Connection {
  online = false;
  private ws: WebSocket | null = null;
  private clock = new ServerClock();
  private lastEvent: number | null = null;
  private tries = 0;
  private pinger: number | undefined;
  private greeted = false;
  private stopped = false;

  constructor(private roomId: number, private token: string, private uplink: Uplink,
              private onMessage: (m: RoomMsg) => void, private onChange: (closeCode?: number) => void) {
    this.open();
  }

  send(msg: Record<string, unknown>) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  /** Send whatever audio is waiting. While offline it stays in the buffer. */
  flush() {
    if (this.online) for (const p of this.uplink.unsent()) this.ws!.send(p);
  }

  close() { this.stopped = true; this.ws?.close(1000); }

  private open() {
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/rooms/${this.roomId}/ws`);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    this.greeted = false;
    ws.onopen = () => this.ping();
    ws.onmessage = (e) => { if (ws === this.ws) this.receive(JSON.parse(e.data as string) as RoomMsg); };
    ws.onclose = (e) => {
      if (ws !== this.ws) return;
      this.online = false;
      clearInterval(this.pinger);
      const final = this.stopped || (FINAL.includes(e.code) && (e.code !== 1000 || this.greeted));
      this.onChange(final ? e.code : undefined);
      if (!final) setTimeout(() => this.open(), 1000 * RETRY_S[Math.min(this.tries++, RETRY_S.length - 1)]);
    };
  }

  private ping() { this.send({ type: "ping", t: Math.round(performance.now() * 1000) }); }

  private pongs = 0;
  private receive(m: RoomMsg) {
    if (m.type === "pong") {
      this.clock.sample(m.t / 1000, m.server_ms, performance.now());
      if (this.greeted) this.send({ type: "clock", origin_ms: this.origin });
      else if (++this.pongs < PINGS) this.ping();       // measured before any audio can delay the answers
      else {
        this.greeted = true;
        this.pongs = 0;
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
