// Side panels: command guide, usage table + summary, activity timeline.
// Everything from the server is inserted with textContent, never as HTML.
import type { ActivityMsg, UsageMsg } from "./protocol";

type Attrs = { class?: string; title?: string };

function el<K extends keyof HTMLElementTagNameMap>(tag: K, attrs: Attrs = {}, ...kids: (Node | string)[]) {
  const node = document.createElement(tag);
  if (attrs.class) node.className = attrs.class;
  if (attrs.title) node.title = attrs.title;
  node.append(...kids);
  return node;
}

export const usd = (v: number) => "$" + v.toFixed(4);
export const inr = (v: number | null) => (v === null ? "₹ --" : "₹" + v.toFixed(2));
const num = (n: number, estimated = false) => (estimated ? "~" : "") + n.toLocaleString("en-US");
export const clock = (s: number) =>
  `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

// ---- command guide ----------------------------------------------------------
const COMMANDS: { keys: string[]; say: string; does: string }[] = [
  { keys: ["delete_last_word"], say: "delete last word", does: "removes the last word" },
  { keys: ["delete_last_sentence"], say: "delete last sentence", does: "removes the last sentence" },
  { keys: ["delete_last_line"], say: "delete last line", does: "removes the last line" },
  { keys: ["replace"], say: "change Friday to Monday", does: "replaces the last match" },
  { keys: ["remove_last_utterance"], say: "scratch that", does: "removes your last utterance" },
  { keys: ["undo"], say: "undo", does: "reverts the last change" },
  { keys: ["new_line"], say: "new line", does: "breaks the line" },
  { keys: ["new_paragraph"], say: "new paragraph", does: "leaves a blank line" },
];

export function buildGuide(root: HTMLElement) {
  const items = COMMANDS.map((c) => {
    const li = el("li", {}, el("span", { class: "say" }, `“${c.say}”`), el("span", { class: "does" }, c.does));
    root.append(li);
    return { keys: c.keys, li };
  });
  return (used: string[]) => {
    for (const { keys, li } of items) {
      if (!keys.some((k) => used.includes(k))) continue;
      li.classList.remove("hit"); void li.offsetWidth; li.classList.add("hit");
    }
  };
}

// ---- usage ------------------------------------------------------------------
const cost = (dollars: string, rupees: string) => el("td", {}, dollars, el("small", {}, rupees));

export function renderUsage(table: HTMLTableElement, summary: HTMLElement, note: HTMLElement, m: UsageMsg) {
  const head = el("tr", {}, ...["Model", "Calls", "Tok in", "Tok out", "Audio", "Cost"].map((h) => el("th", {}, h)));
  const rows = m.rows.map((r) =>
    el("tr", {},
      el("td", { title: r.model }, el("span", { class: "purpose " + r.purpose }, r.purpose === "speech" ? "Speech" : "Cleanup")),
      el("td", {}, num(r.calls)),
      el("td", {}, num(r.tokens_in, r.estimated)),
      el("td", {}, num(r.tokens_out, r.estimated)),
      el("td", {}, r.audio_s ? `${r.audio_s.toFixed(1)}s` : "–"),
      r.priced ? cost((r.estimated ? "~" : "") + usd(r.usd), inr(r.inr)) : el("td", {}, "unpriced")));
  if (!rows.length) rows.push(el("tr", { class: "empty" }, el("td", {}, "No Gemini calls yet")));
  const t = m.total;
  const foot = el("tr", { class: "total" }, el("td", {}, "Total"), el("td", {}, num(t.calls)), el("td", {}, num(t.tokens_in)),
    el("td", {}, num(t.tokens_out)), el("td", {}, t.audio_s ? `${t.audio_s.toFixed(1)}s` : "–"), cost(usd(t.usd), inr(t.inr)));
  if (!m.rows.length) (rows[0].firstChild as HTMLTableCellElement).colSpan = 6;
  table.replaceChildren(el("thead", {}, head), el("tbody", {}, ...rows), el("tfoot", {}, foot));
  summary.textContent = m.summary;
  note.textContent = "~ estimated from audio length. Paid-tier list prices; the free tier bills nothing. " +
    (m.usd_inr === null ? "Set USD_INR in .env to show rupees." : `Rate: $1 = ₹${m.usd_inr}.`);
}

// ---- activity ---------------------------------------------------------------
const PATHS: Record<ActivityMsg["path"], string> = {
  grammar: "grammar · no LLM", fast: "instant · no LLM", llm: "cleanup LLM", fallback: "fallback", ignored: "ignored",
};

export function addActivity(list: HTMLElement, m: ActivityMsg) {
  const kind = m.path === "ignored" ? "ignored" : m.kind;
  const meta = [PATHS[m.path]];
  if (m.latency_ms !== null) meta.push(`${(m.latency_ms / 1000).toFixed(1)}s`);
  if (m.tokens_in + m.tokens_out) meta.push(`${num(m.tokens_in + m.tokens_out)} tok`, usd(m.usd));
  list.querySelector(".placeholder")?.remove();
  list.prepend(el("li", { class: "event " + kind },
    el("div", { class: "row" }, el("span", { class: "badge" }, kind), el("span", { class: "said" }, m.said || "(no words)")),
    el("div", { class: "action" }, m.action),
    el("div", { class: "meta" }, meta.join("  ·  "))));
}

export function clearActivity(list: HTMLElement) {
  list.replaceChildren(el("li", { class: "placeholder" }, "What you say in this run appears here."));
}
