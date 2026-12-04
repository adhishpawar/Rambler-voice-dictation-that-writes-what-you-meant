// The voice orb and waveform, drawn on one canvas and driven by microphone volume.

export type OrbState = "offline" | "idle" | "listening" | "speaking" | "processing" | "reconnecting" | "error";

const COLORS: Record<OrbState, [string, string]> = {
  offline: ["#3b4256", "#232838"],
  idle: ["#6d7cff", "#2a2f6b"],
  listening: ["#35e0c2", "#0e5a66"],
  speaking: ["#55f2ff", "#6b5cff"],
  processing: ["#ffc15e", "#8a3ff0"],
  reconnecting: ["#ffc15e", "#5a4416"],
  error: ["#ff5d6c", "#5c1622"],
};
const BARS = 72;

export class Orb {
  private ctx: CanvasRenderingContext2D;
  private state: OrbState = "offline";
  private levels = new Array<number>(BARS).fill(0);
  private level = 0;
  private smooth = 0;
  private t = 0;
  private calm = window.matchMedia("(prefers-reduced-motion: reduce)");

  constructor(private canvas: HTMLCanvasElement) {
    this.ctx = canvas.getContext("2d")!;
    const frame = () => { this.draw(); requestAnimationFrame(frame); };
    requestAnimationFrame(frame);
  }

  setState(s: OrbState) { this.state = s; }

  /** RMS of one audio frame, 0..1. */
  pushLevel(rms: number) { this.level = Math.min(1, rms * 7); }

  private draw() {
    const { canvas, ctx } = this;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const still = this.calm.matches;
    this.t += still ? 0 : 0.016;
    this.smooth += (this.level - this.smooth) * 0.18;
    this.level *= 0.9;
    this.levels.push(this.smooth);
    this.levels.shift();

    const [a, b] = COLORS[this.state];
    const cx = w / 2, cy = h / 2;
    const active = this.state === "listening" || this.state === "speaking";
    const breathe = still ? 0 : Math.sin(this.t * (this.state === "processing" ? 6 : 1.8)) * 0.035;
    const r = h * 0.24 * (1 + breathe + (active ? this.smooth * 0.35 : 0));

    // waveform: mirrored bars flowing out from the orb
    const span = Math.max(0, w / 2 - r - 34);
    for (let i = 0; i < BARS; i++) {
      const f = i / BARS;
      const v = this.levels[BARS - 1 - i];
      const bh = 2 + v * h * 0.55 * (1 - f);
      const x = r + 22 + f * span;
      ctx.globalAlpha = 0.85 * (1 - f) + 0.08;
      ctx.fillStyle = a;
      ctx.fillRect(cx + x, cy - bh / 2, 2.5, bh);
      ctx.fillRect(cx - x - 2.5, cy - bh / 2, 2.5, bh);
    }
    ctx.globalAlpha = 1;

    const glow = ctx.createRadialGradient(cx, cy, r * 0.2, cx, cy, r * 2.1);
    glow.addColorStop(0, a + "aa");
    glow.addColorStop(0.45, b + "55");
    glow.addColorStop(1, b + "00");
    ctx.fillStyle = glow;
    ctx.beginPath(); ctx.arc(cx, cy, r * 2.1, 0, Math.PI * 2); ctx.fill();

    const core = ctx.createRadialGradient(cx - r * 0.35, cy - r * 0.4, r * 0.1, cx, cy, r);
    core.addColorStop(0, "#ffffff");
    core.addColorStop(0.28, a);
    core.addColorStop(1, b);
    ctx.fillStyle = core;
    ctx.beginPath();
    for (let i = 0; i <= 90; i++) {
      const ang = (i / 90) * Math.PI * 2;
      const wob = still ? 0 : Math.sin(ang * 3 + this.t * 3) * Math.sin(ang * 5 - this.t * 2) * (0.015 + this.smooth * 0.11);
      const rr = r * (1 + wob);
      ctx.lineTo(cx + Math.cos(ang) * rr, cy + Math.sin(ang) * rr);
    }
    ctx.fill();

    // orbiting rings; faster while processing
    ctx.strokeStyle = a;
    ctx.lineWidth = 1.2;
    const speed = this.state === "processing" || this.state === "reconnecting" ? 3.2 : 0.55;
    [[1.32, 1.5, 0.7], [1.56, -1, 0.4], [1.82, 0.65, 0.22]].forEach(([k, dir, alpha]) => {
      const start = this.t * speed * dir;
      ctx.globalAlpha = alpha;
      ctx.beginPath(); ctx.arc(cx, cy, r * k, start, start + Math.PI * 1.25); ctx.stroke();
    });
    ctx.globalAlpha = 1;
  }
}
