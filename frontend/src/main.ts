import "./style.css";
import workletUrl from "./audio-worklet.js?url";
import { Orb, type OrbState } from "./orb";
import { addActivity, buildGuide, clearActivity, clock, inr, renderUsage, usd } from "./panels";
import type { ClientMsg, DocMsg, ProblemMsg, ServerMsg, StatusValue, UsageMsg } from "./protocol";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const docEl = $("doc"), partialEl = $("partial");
const dictateBtn = $<HTMLButtonElement>("dictate"), dictateLabel = $("dictate-label");
const undoBtn = $<HTMLButtonElement>("undo"), copyBtn = $<HTMLButtonElement>("copy");
const statusPill = $("status"), statusLabel = $("status-label"), caption = $("orb-caption"), toast = $("toast");
const runTime = $("run-time"), runCount = $("run-count"), runCost = $("run-cost"), runState = $("run-state");
const usageTable = $<HTMLTableElement>("usage-table"), usageSummary = $("usage-summary"), usageNote = $("usage-note");
const activity = $("activity");
const problemBox = $("problem"), problemTitle = $("problem-title"), problemHint = $("problem-hint");
const problemClose = $<HTMLButtonElement>("problem-close");

const orb = new Orb($<HTMLCanvasElement>("orb"));
const flashCommand = buildGuide($("guide"));

let ws: WebSocket | null = null;
let ctx: AudioContext | null = null;
let stream: MediaStream | null = null;
let dictating = false;
let docText = "";
let serverStatus: StatusValue | "offline" = "offline";
let statusDetail = "";
let lastVoice = 0;
let usage: UsageMsg | null = null;
let usageAt = 0;
let blocked = false;                    // a problem that makes dictation impossible (no API key)

// ---- socket ---------------------------------------------------------------
function send(msg: ClientMsg) {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => { hideProblem(); setStatus("listening"); if (dictating) send({ type: "start" }); };
  ws.onclose = () => {
    setStatus("offline");
    if (usage && usage.state !== "stopped") { usage = { ...usage, state: "stopped" }; tick(); }
    setTimeout(connect, 1000);          // the server owns the document: a reconnect starts a fresh one
  };
  ws.onmessage = (e) => handle(JSON.parse(e.data as string) as ServerMsg);
}

function handle(m: ServerMsg) {
  switch (m.type) {
    case "partial": partialEl.textContent = " " + m.text; break;
    case "doc": renderDoc(m); break;
    case "status": setStatus(m.value, m.detail); break;
    case "notice": showToast(m.text); break;
    case "usage": onUsage(m); break;
    case "problem": showProblem(m); break;
    case "activity":
      if (m.run_id === usage?.run_id) addActivity(activity, m);
      flashCommand(m.commands);
      break;
  }
}

// ---- problems (key, quota, network) ----------------------------------------
function showProblem(m: ProblemMsg) {
  problemTitle.textContent = m.title;
  problemHint.textContent = m.hint;
  problemBox.dataset.code = m.code;
  problemBox.hidden = false;
  problemClose.hidden = m.blocking;
  if (m.blocking) { blocked = true; dictateBtn.disabled = true; }
}

function hideProblem() {
  blocked = false;
  dictateBtn.disabled = false;
  problemBox.hidden = true;
}
problemClose.onclick = () => (problemBox.hidden = true);

// ---- run telemetry --------------------------------------------------------
function onUsage(m: UsageMsg) {
  if (m.run_id !== usage?.run_id) {
    const isNewRun = m.state === "running" && m.counts.utterances + m.counts.ignored === 0;
    if (!isNewRun) return;              // a late update from an older run
    clearActivity(activity);
  }
  usage = m;
  usageAt = performance.now();
  renderUsage(usageTable, usageSummary, usageNote, m);
  tick();
}

function tick() {
  if (!usage) return;
  const live = usage.state === "running" ? (performance.now() - usageAt) / 1000 : 0;
  runTime.textContent = clock(usage.duration_s + live);
  runCount.textContent = String(usage.counts.utterances);
  runCost.textContent = `${usd(usage.total.usd)} · ${inr(usage.total.inr)}`;
  runState.textContent = usage.state === "running" ? "live" : usage.state === "stopping" ? "finishing" : "final";
  runState.className = "chip " + usage.state;
}
setInterval(tick, 500);

// ---- document ---------------------------------------------------------------
function renderDoc(m: DocMsg) {
  const changed = m.text !== docText;
  docText = m.text;
  docEl.replaceChildren();
  const h = m.highlight;
  if (h && h.end > h.start && h.end <= m.text.length) {
    const span = document.createElement("span");
    span.className = "hl";
    span.textContent = m.text.slice(h.start, h.end);
    docEl.append(m.text.slice(0, h.start), span, m.text.slice(h.end));
  } else {
    docEl.append(m.text);
  }
  if (changed && !h) {                 // soft swap when cleaned text replaces the raw text
    docEl.classList.remove("swap"); void docEl.offsetWidth; docEl.classList.add("swap");
  }
  partialEl.textContent = "";
  undoBtn.disabled = m.undo_label === null;
  undoBtn.title = m.undo_label ?? "";
}

// ---- status ---------------------------------------------------------------
const CAPTIONS: Record<OrbState, [string, string]> = {
  offline: ["offline", "Reconnecting to the server…"],
  idle: ["ready", "Press Dictate to start a run"],
  listening: ["listening", "Listening"],
  speaking: ["hearing you", "Hearing you"],
  processing: ["processing", "Working on it"],
  reconnecting: ["reconnecting", "Reconnecting to speech recognition…"],
  error: ["error", "Something went wrong"],
};

function orbState(): OrbState {
  if (serverStatus === "offline" || serverStatus === "error" || serverStatus === "reconnecting") return serverStatus;
  if (serverStatus === "processing") return "processing";
  if (!dictating) return "idle";
  return performance.now() - lastVoice < 350 ? "speaking" : "listening";
}

function paintStatus() {
  const s = blocked ? "error" : orbState();
  orb.setState(s);
  statusPill.dataset.state = s;
  statusLabel.textContent = blocked ? "unavailable" : CAPTIONS[s][0];
  caption.textContent = blocked ? "Dictation is unavailable" : s === "error" && statusDetail ? statusDetail : CAPTIONS[s][1];
}

function setStatus(v: StatusValue | "offline", detail = "") {
  serverStatus = v;
  statusDetail = detail;
  if (v === "error" && dictating) stopDictation(false);
  paintStatus();
}
setInterval(paintStatus, 150);

let toastTimer: number | undefined;
function showToast(text: string) {
  toast.textContent = text;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove("show"), 2400);
}

// ---- microphone -----------------------------------------------------------
function onFrame(buf: ArrayBuffer) {
  if (!dictating) return;
  const pcm = new Int16Array(buf);
  let sum = 0;
  for (const v of pcm) sum += v * v;
  const rms = Math.sqrt(sum / (pcm.length || 1)) / 32768;
  orb.pushLevel(rms);
  if (rms > 0.015) lastVoice = performance.now();
  if (ws?.readyState === WebSocket.OPEN) ws.send(buf);
}

async function startDictation() {
  if (!blocked) hideProblem();
  dictateBtn.disabled = true;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    ctx = new AudioContext({ latencyHint: "interactive" });
    await ctx.audioWorklet.addModule(workletUrl);
    const node = new AudioWorkletNode(ctx, "pcm-capture");
    node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => onFrame(e.data);
    ctx.createMediaStreamSource(stream).connect(node);
  } catch {
    stream?.getTracks().forEach((t) => t.stop());
    showToast("Microphone unavailable or access denied");
    return;
  } finally {
    dictateBtn.disabled = blocked;
  }
  dictating = true;
  dictateLabel.textContent = "Stop";
  dictateBtn.classList.add("on");
  if (serverStatus === "error") serverStatus = "listening";
  send({ type: "start" });
  paintStatus();
}

function stopDictation(notify = true) {
  dictating = false;
  if (notify) send({ type: "stop" });
  stream?.getTracks().forEach((t) => t.stop());
  void ctx?.close();
  stream = null; ctx = null;
  dictateLabel.textContent = "Dictate";
  dictateBtn.classList.remove("on");
  paintStatus();
}

// ---- controls -------------------------------------------------------------
dictateBtn.onclick = () => (dictating ? stopDictation() : void startDictation());
undoBtn.onclick = () => send({ type: "undo" });
copyBtn.onclick = async () => {
  await navigator.clipboard.writeText(docText);
  showToast("Copied");
};

clearActivity(activity);
paintStatus();
connect();
