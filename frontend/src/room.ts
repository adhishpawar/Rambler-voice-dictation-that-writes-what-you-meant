import "./style.css";
import "./room.css";
import qrcode from "qrcode-generator";
import * as api from "./api";
import { Chat, type ChatItem, type ChatMessage } from "./chat";
import { Connection, type PersonState, type RoomMsg } from "./connection";
import { $, button, confirmBox, dateTime, duration, el, showToast, time } from "./dom";
import { level, type Mic, micProblem, startMic } from "./mic";
import { Uplink } from "./uplink";

const query = new URLSearchParams(location.search);
const roomId = Number(query.get("id")) || 0;
type View = "notice" | "join" | "live";
const show = (v: View) => (["notice", "join", "live"] as View[]).forEach((x) => ($(`${x}-view`).hidden = x !== v));

function notice(title: string, text: string, ...actions: HTMLElement[]) {
  $("notice-title").textContent = title;
  $("notice-text").textContent = text;
  $("notice-actions").replaceChildren(...actions, button("Home", () => (location.href = "/")));
  show("notice");
}

// ---- join -------------------------------------------------------------------
function joinView(message = "") {
  const code = $<HTMLInputElement>("code"), name = $<HTMLInputElement>("name");
  code.value = (query.get("code") ?? "").replace(/\D/g, "").slice(0, 4);
  name.value = api.myName();
  $("join-error").textContent = message;
  code.oninput = () => (code.value = code.value.replace(/\D/g, "").slice(0, 4));
  let test: Mic | null = null;
  const stopTest = () => { test?.stop(); test = null; $("test").textContent = "Test microphone"; $("meter").style.width = "0"; };
  $("test").onclick = async () => {
    if (test) return stopTest();
    try {
      let heard = false;
      test = await startMic((buf) => {
        const l = level(buf);
        $("meter").style.width = `${Math.min(100, l * 600)}%`;
        if (l > 0.015 && !heard) { heard = true; $("test-note").textContent = "Your microphone works."; }
      }, stopTest);
      $("test").textContent = "Stop test";
      $("test-note").textContent = "Say something.";
    } catch (e) { $("test-note").textContent = micProblem(e); }
  };
  $<HTMLFormElement>("join").onsubmit = async (e) => {
    e.preventDefault();
    $("join-error").textContent = "";
    try {
      api.rememberName(name.value.trim());
      const id = await api.joinRoom(code.value, name.value);
      stopTest();
      location.replace(`/room.html?id=${id}`);
    } catch (err) { $("join-error").textContent = (err as Error).message; }
  };
  show("join");
  (code.value ? name : code).focus();
}

// ---- transcript ---------------------------------------------------------------
const chat = new Chat(), list = $("chat"), rows = new Map<number, HTMLElement>();
let everyone = new Map<number, api.Person>();
let me: { id: number; name: string; is_host: boolean } | null = null;
let conn: Connection | null = null;
let editing: number | null = null;
let ended = false;

function body(m: ChatItem): (Node | string)[] {
  if (m.status === "gap") return [el("em", {}, `About ${Math.round(((m.ended_at ?? m.started_at) - m.started_at) / 1000)} s of speech is missing`)];
  if (m.status === "speaking") return [el("span", { class: "partial" }, m.partial ? `${m.partial} …` : "…")];
  if (m.status === "failed") return m.text ? [m.text, el("em", {}, " Part of this may be missing")] : [el("em", {}, "This could not be transcribed")];
  return [m.text];
}

function draw(m: ChatItem) {
  let row = rows.get(m.id);
  if (!row) rows.set(m.id, (row = el("li", { class: "line" })));
  if (editing === m.id) return row;                    // do not take the text away while it is being corrected
  const person = everyone.get(m.participant_id ?? 0);
  row.dataset.colour = person?.colour ?? "";
  row.dataset.status = m.status;
  const meta = [time(m.started_at)];
  if (m.late) meta.push("arrived late");
  if (m.edited) meta.push("edited");
  const text = el("p", {}, ...body(m));
  const tools = el("span", { class: "tools" });
  if (m.raw && m.raw !== m.text) {
    const original = el("p", { class: "original hint" }, m.raw);
    original.hidden = true;
    tools.append(button("Show original", () => (original.hidden = !original.hidden)));
    text.after(original);
    row.replaceChildren(el("div", { class: "who" }, el("b", {}, person?.name ?? "Unknown"), el("time", {}, meta.join(" · ")), tools), text, original);
  } else {
    row.replaceChildren(el("div", { class: "who" }, el("b", {}, person?.name ?? "Unknown"), el("time", {}, meta.join(" · ")), tools), text);
  }
  if (!ended && m.participant_id === me?.id && ["pending", "clean", "raw", "failed"].includes(m.status))
    tools.append(button("Edit", () => edit(m.id)));
  return row;
}

function edit(id: number) {
  const m = chat.items.find((x) => x.id === id), row = rows.get(id);
  if (!m || !row) return;
  editing = id;
  const box = el("textarea", { "aria-label": "Correct your message" });
  box.value = m.text;
  const done = (save: boolean) => {
    if (save && !conn?.online) return showToast("You're offline. Your correction is still here; save it in a moment.");
    editing = null;
    if (save) conn?.send({ type: "edit", message_id: id, text: box.value });
    const now = chat.items.find((x) => x.id === id);
    if (now) draw(now);
  };
  box.onkeydown = (e) => { if (e.key === "Escape") done(false); if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); done(true); } };
  row.querySelector("p")!.replaceWith(el("div", { class: "edit" }, box, button("Save", () => done(true)), button("Cancel", () => done(false))));
  box.focus();
}

const wrap = list.parentElement!;
const atEnd = () => list.scrollHeight - list.scrollTop - list.clientHeight < 80;
list.onscroll = () => ($("jump").hidden = atEnd());
$("jump").onclick = () => list.scrollTo({ top: list.scrollHeight });

/** The name is shown once for messages of one person that follow each other. */
function group(i: number) {
  const m = chat.items[i], before = chat.items[i - 1];
  if (m) rows.get(m.id)?.classList.toggle("same", !!before && before.participant_id === m.participant_id && m.started_at - before.started_at < 60_000);
}

function place(id: number, i: number) {
  const follow = atEnd();
  if (i < 0) {
    if (editing === id) editing = null;
    rows.get(id)?.remove();
    rows.delete(id);
    chat.items.forEach((_, n) => group(n));
  } else {
    const row = draw(chat.items[i]), next = chat.items[i + 1];
    const before = next ? rows.get(next.id) ?? null : null;
    if (row.parentElement !== list || row.nextElementSibling !== before) list.insertBefore(row, before);
    group(i); group(i + 1);
  }
  wrap.classList.toggle("empty", !chat.items.length);
  if (follow) list.scrollTo({ top: list.scrollHeight }); else $("jump").hidden = false;
}
const apply = (m: ChatMessage) => place(m.id, chat.apply(m));

function replaceAll(messages: ChatMessage[]) {
  chat.items.length = 0;
  rows.clear();
  list.replaceChildren();
  messages.forEach(apply);
  wrap.classList.toggle("empty", !messages.length);
}

// ---- ended --------------------------------------------------------------------
async function endedView() {
  let t: api.Transcript;
  try { t = await api.transcript(roomId); } catch (e) {
    const gone = (e as api.ApiError).status === 404;
    return notice(gone ? "This session no longer exists" : "Can't open this session", gone ? "The host may have deleted it." : (e as Error).message);
  }
  if (!t.ended_at) return joinView(`“${t.title}” is live. Enter its code to join.`);
  ended = true;
  everyone = new Map(t.people.map((p) => [p.id, p]));
  $("live-view").classList.add("ended");
  $("title").textContent = t.title;
  $("sub").textContent = `${dateTime(t.started_at)} · ${duration(t.ended_at - t.started_at)}`;
  $("people").replaceChildren(...t.people.map((p) => el("li", {}, dot(p.colour), p.name)));
  $("banner").hidden = true;
  show("live");
  replaceAll(t.messages);
  const save = (format: "txt" | "json") => void api.download(roomId, t.title, format).catch((e: Error) => showToast(e.message));
  $("save-txt").onclick = () => save("txt");
  $("save-json").onclick = () => save("json");
  $("copy").onclick = async () => {
    const text = t.messages.filter((m) => m.text).map((m) => `[${time(m.started_at)}] ${everyone.get(m.participant_id ?? 0)?.name}: ${m.text}`).join("\n");
    await navigator.clipboard.writeText(text).then(() => showToast("Copied"), () => showToast("Copying is not allowed here. Download the text instead."));
  };
}

// ---- live ----------------------------------------------------------------------
const dot = (colour: string) => { const d = el("span", { class: "person-dot", "aria-hidden": "true" }); d.dataset.colour = colour; return d; };
const STATES = { speaking: "Speaking", listening: "Listening", silent: "No sound", muted: "Muted", offline: "Offline" };

function people(list: PersonState[]) {
  $("people").replaceChildren(...list.map((p) => {
    everyone.set(p.id, p);
    const state = p.state !== "offline" && p.delay_s ? `Delayed ${p.delay_s} s` : STATES[p.state];
    const s = el("span", { class: "state" }, state);
    s.dataset.state = p.state !== "offline" && p.delay_s ? "delayed" : p.state;
    return el("li", {}, dot(p.colour), el("span", {}, p.name + (p.id === me?.id ? " (you)" : "")), s);
  }));
  $("people-toggle").textContent = `People (${list.length})`;
}

function live(token: string) {
  const uplink = new Uplink(crypto.getRandomValues(new Uint32Array(1))[0]);
  let mic: Mic | null = null, starting = false, over = false, lastFrame = 0, startedAt = 0;
  let problem: { title: string; hint: string } | null = null;
  let wake: WakeLockSentinel | null = null;

  const banner = () => {
    const behind = Math.round(uplink.behindSeconds);
    const b = !conn?.online ? { title: "Offline", hint: mic ? "Recording on this device for up to 60 s." : "Reconnecting…" }
      : behind >= 3 ? { title: "Slow connection", hint: `Your speech is saved and will catch up (${behind} s behind).` } : problem;
    $("banner").hidden = !b || !everyone.size;
    $("banner").dataset.code = b === problem ? "problem" : "network";
    $("banner-close").hidden = b !== problem;
    if (b) { $("banner-title").textContent = b.title; $("banner-hint").textContent = b.hint; }
  };
  $("banner-close").onclick = () => { problem = null; banner(); };

  const paintMute = () => {
    const b = $<HTMLButtonElement>("mute");
    b.textContent = mic ? "Mute" : "Unmute";
    b.classList.toggle("on", !!mic);
    b.setAttribute("aria-pressed", String(!!mic));
    b.disabled = starting;
    note();
  };
  const note = () => {
    const text = !mic ? "You are muted" : performance.now() - lastFrame > 2000 ? "No sound comes from your microphone" : "Your microphone is on";
    if ($("mic-note").textContent !== text) $("mic-note").textContent = text;
  };

  const keepAwake = async () => { wake = (await navigator.wakeLock?.request("screen").catch(() => null)) ?? null; };

  function stopMic() { mic?.stop(); mic = null; }

  function mute() {
    stopMic();
    uplink.pause();
    conn?.flush();
    conn?.send({ type: "mute", on: true });
    void wake?.release();
    paintMute(); banner();
  }

  async function unmute() {
    starting = true; paintMute();
    try {
      mic = await startMic((buf) => {
        lastFrame = performance.now();
        uplink.push(buf, lastFrame - 30);
        conn?.flush();
      }, () => { mute(); showToast("The microphone was disconnected"); });
      if (over) return stopMic();                    // the session went on without this page meanwhile
      lastFrame = performance.now();
      problem = null;
      conn?.send({ type: "mute", on: false });
      void keepAwake();
    } catch (e) { problem = { title: "Microphone unavailable", hint: micProblem(e) }; }
    starting = false; paintMute(); banner();
  }
  $("mute").onclick = () => (mic ? mute() : void unmute());

  document.addEventListener("visibilitychange", () => { if (!document.hidden && mic) { mic.resume(); void keepAwake(); } });
  window.addEventListener("beforeunload", (e) => { if (!over && uplink.behindSeconds > 1) e.preventDefault(); });
  setInterval(() => {
    // Phones stop the sound of a hidden page or a locked screen without telling us.
    if (mic && performance.now() - lastFrame > 2000) { uplink.pause(); conn?.flush(); }
    if (startedAt && !ended) $("sub").textContent = duration(Date.now() - startedAt);
    if (!over) { banner(); note(); }
  }, 1000);

  function onMessage(m: RoomMsg) {
    switch (m.type) {
      case "welcome":
        me = m.me;
        m.everyone.forEach((p) => everyone.set(p.id, p));
        startedAt = m.room.started_at;
        document.title = `${m.room.title} - Rambler`;
        $("title").textContent = m.room.title;
        $("end").hidden = !m.me.is_host;
        void invite(m.room.code);
        show("live");
        if (m.messages) replaceAll(m.messages); else m.events?.forEach(apply);
        conn?.send({ type: "mute", on: !mic });           // it may have changed while offline
        break;
      case "message": apply(m); break;
      case "partial": { const i = chat.partial(m.id, m.text); if (i >= 0) place(m.id, i); break; }
      case "people": people(m.people); break;
      case "problem":
        problem = m;
        if (m.blocking && mic) mute();
        banner();
        break;
      case "error": showToast(m.detail); break;
      case "ended": ended = true; break;
    }
  }

  function onChange(code?: number) {
    banner();
    if (code === undefined) return;
    over = true;
    stopMic();
    uplink.pause();
    const unsent = Math.round(uplink.behindSeconds);
    const missing = unsent ? `About ${unsent} s of what you said could not be sent. ` : "";
    const finished = () => endedView().then(() => {
      if (!missing || !ended) return;
      $("banner-title").textContent = "Some of your speech is missing";
      $("banner-hint").textContent = missing;
      $("banner").dataset.code = "network";
      $("banner-close").hidden = false;
      $("banner").hidden = false;
      $("banner-close").onclick = () => ($("banner").hidden = true);
    });
    if (code === 4401) { api.forgetToken(roomId); void finished(); }
    else if (code === 4404 || ended) void finished();
    else if (code === 4409) notice("This session is open in another tab", missing + "Only one tab at a time can use your microphone.", button("Use this tab", () => location.reload()));
    else if (code === 4410) notice("This session is full", missing + "Someone took your place while you were away. Try again when a person leaves.", button("Try again", () => location.reload()));
    else if (code === 4403) notice("This address isn't allowed", "Open Rambler with the link from the host.");
    else location.href = "/";
  }

  $("leave").onclick = async () => {
    const unsent = Math.round(uplink.behindSeconds);
    if (!conn?.online && unsent && !(await confirmBox("Leave now?", `You're offline. About ${unsent} s of what you said has not been sent and will be lost.`, "Leave"))) return;
    if (mic) mute();
    if (conn?.online) return conn.send({ type: "leave" });
    over = true;
    location.href = "/";
  };
  $("end").onclick = async () => {
    if (await confirmBox("End the session for everyone?", "The transcript is saved. Nobody can add to it afterwards.", "End session")) {
      if (!conn?.online) return showToast("You're offline. Try again when you're connected.");
      if (mic) mute();
      conn.send({ type: "end" });
      showToast("Finishing the last sentences…");
    }
  };
  $("people-toggle").onclick = () => {
    const open = $("people-panel").classList.toggle("open");
    $("people-toggle").setAttribute("aria-expanded", String(open));
  };
  const cost = async () => {
    if (!me?.is_host || document.hidden || ended) return;
    const s = await api.stats(roomId).catch(() => null);
    if (s) $("cost").textContent = `About $${s.usd.toFixed(4)} for ${Math.round(s.speech_s)} s of speech`;
  };
  setInterval(cost, 15_000); setTimeout(cost, 2000);

  paintMute();
  conn = new Connection(roomId, token, uplink, onMessage, onChange);
}

async function invite(code: string) {
  const { public_url } = await api.info().catch(() => ({ public_url: "" }));
  const base = public_url || (["localhost", "127.0.0.1"].includes(location.hostname) ? "" : location.origin);
  const link = base && `${base}/room.html?code=${code}`;
  $("invite-code").textContent = code;
  $("invite-link").textContent = link || "Start Rambler with scripts/serve_lan.ps1 to invite other devices.";
  $("copy-link").hidden = !link;
  const canvas = $<HTMLCanvasElement>("qr");
  canvas.hidden = !link;
  if (link) {
    const qr = qrcode(0, "M");
    qr.addData(link); qr.make();
    const n = qr.getModuleCount(), px = 6, edge = 4;
    canvas.width = canvas.height = (n + 2 * edge) * px;
    const g = canvas.getContext("2d")!;
    g.fillStyle = "#fff"; g.fillRect(0, 0, canvas.width, canvas.height);
    g.fillStyle = "#000";
    for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (qr.isDark(y, x)) g.fillRect((x + edge) * px, (y + edge) * px, px, px);
  }
  const box = $<HTMLDialogElement>("invite-box");
  $("invite").onclick = () => box.showModal();
  $("invite-close").onclick = () => box.close();
  $("copy-link").onclick = () => void navigator.clipboard?.writeText(link).then(() => showToast("Link copied"));
}

const token = roomId ? api.tokenFor(roomId) : undefined;
if (token) live(token);
else if (roomId) void endedView();
else joinView();
