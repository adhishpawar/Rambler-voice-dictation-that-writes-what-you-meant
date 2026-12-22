// The server's clock, measured from here. Local times are performance.now(), which nobody can set wrong.
interface Sample { offset: number; trip: number }

export class ServerClock {
  private samples: Sample[] = [];

  /** Asked at t0, the server said serverMs, the answer came at t1. */
  sample(t0: number, serverMs: number, t1: number) {
    const now = { offset: serverMs - (t0 + t1) / 2, trip: t1 - t0 };
    // A sleeping device may stop its clock. Samples that disagree by more than their round trips allow are old.
    this.samples = this.samples.filter((s) => Math.abs(s.offset - now.offset) <= (s.trip + now.trip) / 2 + 100);
    this.samples.push(now);
    if (this.samples.length > 10) this.samples.shift();
  }

  /** Add this to performance.now() to get UTC ms. A short round trip leaves the least room for error. */
  get offset(): number | null {
    if (!this.samples.length) return null;
    return this.samples.reduce((a, b) => (b.trip < a.trip ? b : a)).offset;
  }
}
