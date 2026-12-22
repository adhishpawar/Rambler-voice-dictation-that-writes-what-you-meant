// Numbered audio packets, kept until the server confirms them. No DOM and no socket, so it can be tested alone.
// Packet: kind u8, number u32, capture time in ms u32 (little-endian), then PCM16.
const AUDIO = 1, PAUSE = 0, HEADER = 9, FRAMES = 3, FRAME_MS = 30;
const PACKET_S = (FRAMES * FRAME_MS) / 1000;
const LIMIT = Math.ceil(60 / PACKET_S);              // 60 s not received yet, and 60 s received but not saved

interface Packet { seq: number; data: ArrayBuffer }

export class Uplink {
  readonly stream: number;
  private packets: Packet[] = [];
  private frames: ArrayBuffer[] = [];
  private startedAt = 0;
  private nextSeq = 0;
  private sent = -1;                                 // highest number handed out on this connection
  private received = -1;
  private paused = true;

  constructor(stream: number) { this.stream = stream; }

  push(frame: ArrayBuffer, captureMs: number) {
    if (!this.frames.length) this.startedAt = captureMs;
    this.paused = false;
    this.frames.push(frame);
    if (this.frames.length === FRAMES) this.flush();
  }

  /** Muted, or no more sound is coming: the server closes the sentence here. */
  pause() {
    if (this.paused) return;
    const at = this.startedAt + FRAME_MS * (this.frames.length || FRAMES);
    this.flush();
    this.add(PAUSE, at, []);
    this.paused = true;
  }

  unsent(): ArrayBuffer[] {
    const out = this.packets.filter((p) => p.seq > this.sent);
    if (out.length) this.sent = out[out.length - 1].seq;
    return out.map((p) => p.data);
  }

  acked(received: number, saved: number) {
    this.received = Math.max(this.received, received);
    this.packets = this.packets.filter((p) => p.seq > saved);
    this.trim();
  }

  /** A new connection: send again from the packet the server wants. */
  resume(nextAudio: number) {
    this.received = nextAudio - 1;
    this.sent = nextAudio - 1;
  }

  get behindSeconds(): number {
    return this.packets.reduce((n, p) => n + (p.seq > this.received ? 1 : 0), 0) * PACKET_S;
  }

  private flush() {
    if (this.frames.length) this.add(AUDIO, this.startedAt, this.frames);
    this.frames = [];
  }

  private add(kind: number, at: number, frames: ArrayBuffer[]) {
    const data = new Uint8Array(HEADER + frames.reduce((n, f) => n + f.byteLength, 0));
    const view = new DataView(data.buffer);
    view.setUint8(0, kind);
    view.setUint32(1, this.nextSeq, true);
    view.setUint32(5, Math.max(0, Math.round(at)), true);
    let pos = HEADER;
    for (const f of frames) { data.set(new Uint8Array(f), pos); pos += f.byteLength; }
    this.packets.push({ seq: this.nextSeq++, data: data.buffer });
    this.trim();
  }

  private trim() {
    // Lost speech leaves a hole in the numbers, which the server shows as a gap. What the server already has
    // is only kept in case it restarts, so that part goes silently.
    const held = this.packets.filter((p) => p.seq <= this.received), waiting = this.packets.slice(held.length);
    if (held.length > LIMIT || waiting.length > LIMIT) this.packets = [...held.slice(-LIMIT), ...waiting.slice(-LIMIT)];
  }
}
