// The server's HTTP routes for shared sessions, and what this browser remembers about them.
import type { ChatMessage } from "./chat";

export interface LiveRoom { id: number; title: string; host: string; started_at: number; people: number; max: number }
export interface PastRoom { id: number; title: string; started_at: number; ended_at: number | null; people: string[]; is_host: boolean }
export interface Person { id: number; name: string; colour: string }
export interface Transcript { id: number; title: string; started_at: number; ended_at: number | null; people: Person[]; messages: ChatMessage[] }
export interface Stats { usd: number; speech_s: number }

export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

function deviceId(): string {
  let id = localStorage.getItem("rambler-device");
  if (!id) {
    id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
    localStorage.setItem("rambler-device", id);
  }
  return id;
}

const tokens = (): Record<string, string> => JSON.parse(localStorage.getItem("rambler-tokens") ?? "{}");
export const tokenFor = (id: number): string | undefined => tokens()[id];
export const saveToken = (id: number, token: string) =>
  localStorage.setItem("rambler-tokens", JSON.stringify({ ...tokens(), [id]: token }));
export function forgetToken(id: number) {
  const { [id]: _, ...rest } = tokens();
  localStorage.setItem("rambler-tokens", JSON.stringify(rest));
}

async function call(method: string, path: string, body?: unknown, token?: string): Promise<Response> {
  const headers: Record<string, string> = { "X-Rambler-Device": deviceId() };
  if (body) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = `Bearer ${token}`;
  let r: Response;
  try {
    r = await fetch(`/api${path}`, { method, headers, body: body ? JSON.stringify(body) : undefined });
  } catch {
    throw new ApiError(0, "Can't reach Rambler. Check that it is running and that you are on the same Wi-Fi.");
  }
  if (!r.ok) {
    const detail = await r.json().then((j) => j.detail, () => null);
    throw new ApiError(r.status, typeof detail === "string" ? detail : "Something went wrong. Try again.");
  }
  return r;
}
const json = async <T>(r: Promise<Response>) => (await r).json() as Promise<T>;

export const info = () => json<{ public_url: string; missing_key: boolean }>(call("GET", "/info"));
export const liveRooms = () => json<LiveRoom[]>(call("GET", "/rooms"));
export const pastRooms = () => json<PastRoom[]>(call("GET", "/history"));
export const transcript = (id: number) => json<Transcript>(call("GET", `/rooms/${id}/transcript`, undefined, tokenFor(id)));
export const stats = (id: number) => json<Stats>(call("GET", `/rooms/${id}/stats`, undefined, tokenFor(id)));
export const deleteRoom = (id: number) => call("DELETE", `/rooms/${id}`, undefined, tokenFor(id)).then(() => forgetToken(id));

export async function createRoom(title: string, name: string): Promise<number> {
  const r = await json<{ id: number; token: string }>(call("POST", "/rooms", { title, name }));
  saveToken(r.id, r.token);
  return r.id;
}
export async function joinRoom(code: string, name: string): Promise<number> {
  const r = await json<{ id: number; token: string }>(call("POST", "/rooms/join", { code, name }));
  saveToken(r.id, r.token);
  return r.id;
}

export async function download(id: number, title: string, format: "txt" | "json") {
  const tz = encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
  const blob = await (await call("GET", `/rooms/${id}/transcript?format=${format}&tz=${tz}`, undefined, tokenFor(id))).blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${title.replace(/[^\p{L}\p{N} _-]/gu, "").trim() || "session"}.${format}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}

export const myName = () => localStorage.getItem("rambler-name") ?? "";
export const rememberName = (name: string) => localStorage.setItem("rambler-name", name);
