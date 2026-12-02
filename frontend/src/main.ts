import "./style.css";
import workletUrl from "./audio-worklet.js?url";
import type { ClientMsg, DocMsg, ServerMsg, StatusValue } from "./protocol";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const docEl = $("doc"), partialEl = $("partial"), placeholder = $("placeholder");
const dictateBtn = $<HTMLButtonElement>("dictate"), commandBtn = $<HTMLButtonElement>("command");
const undoBtn = $<HTMLButtonElement>("undo"), copyBtn = $<HTMLButtonElement>("copy");
const dot = $("dot"), statusLabel = $("status-label"), toast = $("toast");

let ws: WebSocket | null = null;
let ctx: AudioContext | null = null;
let stream: MediaStream | null = null;
let dictating = false;
let docText = "";
let serverStatus: StatusValue | "offline" = "offline";

// ---- socket ---------------------------------------------------------------
function send(msg: ClientMsg) {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => { setStatus("listening"); if (dictating) send({ type: "start" }); };
  ws.onclose = () => {
    setStatus("offline");
    setTimeout(connect, 1000);          // the server owns the document: a reconnect starts a fresh one
  };
  ws.onmessage = (e) => handle(JSON.parse(e.data as string) as ServerMsg);
}

function handle(m: ServerMsg) {
  switch (m.type) {
    case "partial": partialEl.textContent = " " + m.text; updatePlaceholder(); break;
    case "doc": renderDoc(m); break;
    case "status": setStatus(m.value, m.detail); break;
    case "notice": showToast(m.text); break;
  }
}

// ---- rendering ------------------------------------------------------------
function renderDoc(m: DocMsg) {
  const changed = m.text !== docText;
  docText = m.text;
  docEl.replaceChildren();
  const h = m.highlight;
  if (h && h.end > h.start && h.end <= m.text.length) {
    docEl.append(m.text.slice(0, h.start));
    const span = document.createElement("span");
    span.className = "hl";
    span.textContent = m.text.slice(h.start, h.end);
    docEl.append(span, m.text.slice(h.end));
  } else {
    docEl.append(m.text);
  }
  if (changed && !h) {                 // soft swap when cleaned text replaces the raw text
    docEl.classList.remove("swap"); void docEl.offsetWidth; docEl.classList.add("swap");
  }
  partialEl.textContent = "";
  undoBtn.disabled = m.undo_label === null;
  undoBtn.title = m.undo_label ?? "";
  updatePlaceholder();
}

function updatePlaceholder() {
  placeholder.classList.toggle("hidden", docText.length > 0 || !!partialEl.textContent);
}

function setStatus(v: StatusValue | "offline", detail = "") {
  serverStatus = v;
  const idle = v === "listening" && !dictating;
  dot.className = "dot " + (idle || v === "offline" ? "" : v);
  statusLabel.textContent =
    v === "offline" ? "offline" : idle ? "ready" : v === "error" && detail ? `error: ${detail}` : v;
  if (v === "error" && dictating) stopDictation(false);
}

let toastTimer: number | undefined;
function showToast(text: string) {
  toast.textContent = text;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove("show"), 2000);
}

// ---- microphone -----------------------------------------------------------
async function startDictation() {
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
  } catch {
    showToast("Microphone access denied");
    return;
  }
  ctx = new AudioContext({ latencyHint: "interactive" });
  await ctx.audioWorklet.addModule(workletUrl);
  const node = new AudioWorkletNode(ctx, "pcm-capture");
  node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => {
    if (dictating && ws?.readyState === WebSocket.OPEN) ws.send(e.data);
  };
  ctx.createMediaStreamSource(stream).connect(node);
  dictating = true;
  dictateBtn.textContent = "■ Stop";
  dictateBtn.classList.add("on");
  send({ type: "start" });
  setStatus(serverStatus === "offline" ? "offline" : "listening");
}

function stopDictation(notify = true) {
  dictating = false;
  if (notify) send({ type: "stop" });
  stream?.getTracks().forEach((t) => t.stop());
  void ctx?.close();
  stream = null; ctx = null;
  dictateBtn.textContent = "🎤 Dictate";
  dictateBtn.classList.remove("on");
  setStatus(serverStatus);
}

// ---- controls -------------------------------------------------------------
dictateBtn.onclick = () => (dictating ? stopDictation() : void startDictation());
undoBtn.onclick = () => send({ type: "undo" });
copyBtn.onclick = async () => {
  await navigator.clipboard.writeText(docText);
  showToast("Copied");
};

function setCommandMode(on: boolean) {
  commandBtn.classList.toggle("holding", on);
  send({ type: "command_mode", on });
}
commandBtn.addEventListener("pointerdown", (e) => { commandBtn.setPointerCapture(e.pointerId); setCommandMode(true); });
commandBtn.addEventListener("pointerup", () => setCommandMode(false));
commandBtn.addEventListener("pointercancel", () => setCommandMode(false));

// Hold Space (outside buttons) as a keyboard alternative.
let spaceHeld = false;
window.addEventListener("keydown", (e) => {
  if (e.code === "Space" && !e.repeat && !(e.target instanceof HTMLButtonElement)) {
    e.preventDefault(); spaceHeld = true; setCommandMode(true);
  }
});
window.addEventListener("keyup", (e) => {
  if (e.code === "Space" && spaceHeld) { spaceHeld = false; setCommandMode(false); }
});

connect();
