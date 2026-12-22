// Microphone capture: 16 kHz mono PCM16 in 30 ms frames.
import workletUrl from "./audio-worklet.js?url";

export interface Mic { stop(): void; resume(): void }

/** `onEnded`: the device took the microphone away (unplugged, permission withdrawn). */
export async function startMic(onFrame: (pcm: ArrayBuffer) => void, onEnded: () => void = () => {}): Promise<Mic> {
  if (!navigator.mediaDevices) throw new Error("insecure");      // browsers offer it on HTTPS and localhost only
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  const ctx = new AudioContext({ latencyHint: "interactive" });
  const stop = () => {
    stream.getTracks().forEach((t) => t.stop());
    if (ctx.state !== "closed") void ctx.close();
  };
  try {
    await ctx.audioWorklet.addModule(workletUrl);
    const node = new AudioWorkletNode(ctx, "pcm-capture");
    node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => onFrame(e.data);
    ctx.createMediaStreamSource(stream).connect(node);
  } catch (e) {
    stop();
    throw e;
  }
  stream.getTracks().forEach((t) => (t.onended = onEnded));
  return { stop, resume: () => void ctx.resume() };
}

/** Loudness of a frame, 0 to 1. */
export function level(buf: ArrayBuffer): number {
  const pcm = new Int16Array(buf);
  let sum = 0;
  for (const v of pcm) sum += v * v;
  return Math.sqrt(sum / (pcm.length || 1)) / 32768;
}

export function micProblem(e: unknown): string {
  if (e instanceof Error && e.message === "insecure") return "Browsers allow the microphone only on an https:// address. Ask the host for the right link.";
  if (e instanceof DOMException && e.name === "NotFoundError") return "No microphone found. You can still read along.";
  return "The microphone is blocked. Allow it in the browser's site settings, then try again. You can still read along.";
}
