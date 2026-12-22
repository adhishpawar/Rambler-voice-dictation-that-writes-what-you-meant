import "./style.css";
import "./room.css";
import * as api from "./api";
import { $, button, confirmBox, dateTime, duration, el, showToast } from "./dom";

const live = $("live"), past = $("past"), code = $<HTMLInputElement>("code");
const names = [$<HTMLInputElement>("join-name"), $<HTMLInputElement>("create-name")];
const open = (id: number) => (location.href = `/room.html?id=${id}`);

names.forEach((n) => (n.value = api.myName()));
code.oninput = () => (code.value = code.value.replace(/\D/g, "").slice(0, 4));

function onSubmit(form: string, error: string, action: () => Promise<number>, name: HTMLInputElement) {
  $<HTMLFormElement>(form).onsubmit = async (e) => {
    e.preventDefault();
    const submit = $(form).querySelector<HTMLButtonElement>("button.primary")!;
    submit.disabled = true;
    $(error).textContent = "";
    try {
      api.rememberName(name.value.trim());
      open(await action());
    } catch (err) {
      $(error).textContent = (err as Error).message;
      submit.disabled = false;
    }
  };
}
onSubmit("join", "join-error", () => api.joinRoom(code.value, names[0].value), names[0]);
onSubmit("create", "create-error", () => api.createRoom($<HTMLInputElement>("title").value, names[1].value), names[1]);

function row(title: string, detail: string, ...actions: HTMLElement[]) {
  return el("li", {}, el("div", {}, el("strong", {}, title), el("span", { class: "hint" }, detail)),
    el("div", { class: "actions" }, ...actions));
}
const empty = (text: string) => el("li", { class: "placeholder" }, text);

let shown = "";
async function showLive() {
  try {
    const rooms = await api.liveRooms();
    const key = JSON.stringify(rooms);
    if (key === shown) return;                     // keeps the focus where it is
    if (shown) void showPast();
    shown = key;
    live.replaceChildren(...rooms.map((r) => {
      const mine = api.tokenFor(r.id);
      return row(r.title, `${r.host} · ${r.people} of ${r.max} · since ${dateTime(r.started_at)}`, button(mine ? "Return" : "Join", () => {
        if (mine) return void open(r.id);
        $("join-error").textContent = `Enter the code for “${r.title}”. ${r.host} has it.`;
        code.focus();
      }));
    }));
    if (!rooms.length) live.append(empty("No live sessions. Create one to start."));
  } catch (e) {
    shown = "";
    live.replaceChildren(empty((e as Error).message));
  }
}

async function showPast() {
  const rooms = (await api.pastRooms().catch(() => [])).filter((r) => r.ended_at);
  past.replaceChildren(...rooms.map((r) => {
    const actions = [
      button("Open", () => open(r.id)),
      button("Download", () => void api.download(r.id, r.title, "txt").catch((e: Error) => showToast(e.message))),
    ];
    if (r.is_host && api.tokenFor(r.id)) actions.push(button("Delete", async () => {
      if (!(await confirmBox(`Delete “${r.title}”?`, "The transcript is removed for everyone. This can't be undone.", "Delete session"))) return;
      await api.deleteRoom(r.id).catch((e: Error) => showToast(e.message));
      void showPast();
    }, "danger"));
    return row(r.title, `${dateTime(r.started_at)} · ${duration(r.ended_at! - r.started_at)} · ${r.people.join(", ")}`, ...actions);
  }));
  if (!rooms.length) past.append(empty("Sessions you take part in are kept here."));
}

void showLive(); void showPast();
setInterval(() => { if (!document.hidden) void showLive(); }, 5000);
