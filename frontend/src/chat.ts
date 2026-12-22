// The transcript as a list ordered by when things were said.
export type Status = "speaking" | "pending" | "clean" | "raw" | "failed" | "gap" | "removed";

export interface ChatMessage {
  id: number;
  participant_id: number | null;
  started_at: number;
  ended_at: number | null;
  raw: string;
  text: string;
  status: Status;
  edited: boolean;
  late: boolean;
}
export type ChatItem = ChatMessage & { partial?: string };

export class Chat {
  readonly items: ChatItem[] = [];

  /** Add or replace a message. Returns its place, or -1 if it is gone. */
  apply(m: ChatMessage): number {
    const old = this.items.findIndex((x) => x.id === m.id);
    if (old >= 0) this.items.splice(old, 1);
    if (m.status === "removed") return -1;
    let i = this.items.length;
    while (i > 0 && this.after(this.items[i - 1], m)) i--;
    this.items.splice(i, 0, { ...m });
    return i;
  }

  /** Live words of a sentence. Returns its place, or -1 if it is not being spoken any more. */
  partial(id: number, text: string): number {
    const i = this.items.findIndex((x) => x.id === id && x.status === "speaking");
    if (i >= 0) this.items[i].partial = text;
    return i;
  }

  private after(a: ChatMessage, b: ChatMessage) {
    return a.started_at > b.started_at || (a.started_at === b.started_at && a.id > b.id);
  }
}
