// Mirrors the WebSocket protocol in the design spec (section 11).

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
export type ServerMsg = PartialMsg | DocMsg | StatusMsg | NoticeMsg;

export type ClientMsg =
  | { type: "start" }
  | { type: "stop" }
  | { type: "undo" }
  | { type: "command_mode"; on: boolean };
