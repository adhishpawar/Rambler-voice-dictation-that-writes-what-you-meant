// Mirrors the WebSocket protocol (design spec section 11 + UI v2 usage/activity messages).

export type StatusValue = "listening" | "processing" | "reconnecting" | "error";

export interface PartialMsg { type: "partial"; text: string }
export interface DocMsg {
  type: "doc";
  text: string;
  highlight: { start: number; end: number } | null;
  undo_label: string | null;
}
export interface StatusMsg { type: "status"; value: StatusValue; detail: string }
export interface NoticeMsg { type: "notice"; text: string }

export interface ProblemMsg {
  type: "problem";
  code: "missing_key" | "invalid_key" | "quota" | "model" | "network" | "timeout" | "other";
  title: string;
  hint: string;
  blocking: boolean;      // true: dictation cannot work until it is fixed
}

export interface UsageRow {
  model: string;
  purpose: "speech" | "cleanup";
  calls: number;
  tokens_in: number;
  tokens_out: number;
  audio_s: number;
  usd: number;
  inr: number | null;
  estimated: boolean;
  priced: boolean;
}
export interface UsageMsg {
  type: "usage";
  run_id: string;
  state: "running" | "stopping" | "stopped";
  duration_s: number;
  rows: UsageRow[];
  total: { calls: number; tokens_in: number; tokens_out: number; audio_s: number; usd: number; inr: number | null };
  counts: { utterances: number; commands: number; llm: number; fast: number; fallback: number; ignored: number };
  usd_inr: number | null;
  summary: string;
}
export interface ActivityMsg {
  type: "activity";
  run_id: string;
  seq: number;
  said: string;
  kind: "command" | "content";
  path: "grammar" | "fast" | "llm" | "fallback" | "ignored";
  action: string;
  notice: string | null;
  commands: string[];
  latency_ms: number | null;
  tokens_in: number;
  tokens_out: number;
  usd: number;
  inr: number | null;
}

export type ServerMsg = PartialMsg | DocMsg | StatusMsg | NoticeMsg | UsageMsg | ActivityMsg | ProblemMsg;

export type ClientMsg =
  | { type: "start" }
  | { type: "stop" }
  | { type: "undo" }
  | { type: "command_mode"; on: boolean };
