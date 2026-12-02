// Captures mic audio, resamples to 16 kHz mono PCM16 and posts 30 ms frames (480 samples).
const TARGET_RATE = 16000;
const FRAME_SAMPLES = 480;

class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / TARGET_RATE;   // `sampleRate` is the AudioContext rate
    this.pos = 0;                            // fractional read position into the input stream
    this.carry = new Float32Array(0);        // unread input samples
    this.out = new Int16Array(FRAME_SAMPLES);
    this.outLen = 0;
  }

  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;

    const buf = new Float32Array(this.carry.length + ch.length);
    buf.set(this.carry); buf.set(ch, this.carry.length);

    // linear-interpolation resample
    while (this.pos + 1 < buf.length) {
      const i = Math.floor(this.pos), f = this.pos - i;
      const s = buf[i] * (1 - f) + buf[i + 1] * f;
      this.out[this.outLen++] = Math.max(-1, Math.min(1, s)) * 32767;
      if (this.outLen === FRAME_SAMPLES) {
        const copy = this.out.slice();
        this.port.postMessage(copy.buffer, [copy.buffer]);
        this.outLen = 0;
      }
      this.pos += this.ratio;
    }
    const used = Math.floor(this.pos);
    this.carry = buf.slice(used);
    this.pos -= used;
    return true;
  }
}

registerProcessor("pcm-capture", PcmCapture);
