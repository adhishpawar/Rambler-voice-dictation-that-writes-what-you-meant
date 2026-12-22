// Small helpers. Text always goes in as text nodes, never as HTML.
type Attrs = { class?: string; title?: string; type?: string; [data: `aria-${string}`]: string };

export const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

export function el<K extends keyof HTMLElementTagNameMap>(tag: K, attrs: Attrs = {}, ...kids: (Node | string)[]) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) if (v) node.setAttribute(k, v);
  node.append(...kids);
  return node;
}

export function button(label: string, onClick: () => void, cls = "") {
  const b = el("button", { type: "button", class: cls }, label);
  b.onclick = onClick;
  return b;
}

let toastTimer: number | undefined;
export function showToast(text: string) {
  const toast = $("toast");
  toast.textContent = text;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove("show"), 2400);
}

/** Ask before something that cannot be undone. */
export function confirmBox(question: string, detail: string, action: string): Promise<boolean> {
  return new Promise((resolve) => {
    const box = el("dialog", { class: "panel confirm" }, el("strong", {}, question), el("p", { class: "hint" }, detail),
      el("div", { class: "actions" }, button("Cancel", () => box.close()), button(action, () => box.close("yes"), "danger")));
    box.onclose = () => { box.remove(); resolve(box.returnValue === "yes"); };
    document.body.append(box);
    box.showModal();
  });
}

export const time = (ms: number) => new Date(ms).toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
export const dateTime = (ms: number) => new Date(ms).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
export function duration(ms: number) {
  const s = Math.max(0, Math.round(ms / 1000)), p = (n: number) => String(n).padStart(2, "0");
  return `${p(Math.floor(s / 3600))}:${p(Math.floor(s / 60) % 60)}:${p(s % 60)}`;
}
