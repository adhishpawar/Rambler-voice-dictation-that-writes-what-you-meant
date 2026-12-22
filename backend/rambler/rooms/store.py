"""SQLite storage for shared sessions. Every change is an event; an event, the message it changes and the
speaker's audio position are written together, so a restart can neither repeat nor lose a sentence.

Used from the event loop's thread only. The file is opened on first use."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS room (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
  code TEXT UNIQUE,                     -- only while the session is live
  created_at INTEGER NOT NULL, ended_at INTEGER);
CREATE TABLE IF NOT EXISTS participant (
  id INTEGER PRIMARY KEY AUTOINCREMENT, room_id INTEGER NOT NULL REFERENCES room(id) ON DELETE CASCADE,
  name TEXT NOT NULL, colour TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, device_hash TEXT NOT NULL,
  is_host INTEGER NOT NULL, joined_at INTEGER NOT NULL, left_at INTEGER,
  audio_stream INTEGER, audio_saved INTEGER);
CREATE TABLE IF NOT EXISTS message (
  id INTEGER PRIMARY KEY AUTOINCREMENT, room_id INTEGER NOT NULL REFERENCES room(id) ON DELETE CASCADE,
  participant_id INTEGER REFERENCES participant(id) ON DELETE CASCADE,
  started_at INTEGER NOT NULL, ended_at INTEGER, raw TEXT NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL,
  edited INTEGER NOT NULL, late INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS event (
  room_id INTEGER NOT NULL REFERENCES room(id) ON DELETE CASCADE, seq INTEGER NOT NULL,
  type TEXT NOT NULL, payload TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY (room_id, seq)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS message_order ON message(room_id, started_at, id);
CREATE INDEX IF NOT EXISTS participant_room ON participant(room_id);
CREATE INDEX IF NOT EXISTS participant_device ON participant(device_hash);
"""


@dataclass
class Message:
    """`raw` is what was heard and never changes once set; `text` is what is shown.
    status: speaking | pending | clean | raw | failed | gap | removed"""
    participant_id: int | None
    started_at: int                      # UTC ms
    ended_at: int | None = None
    raw: str = ""
    text: str = ""
    status: str = "speaking"
    edited: bool = False
    late: bool = False
    id: int = 0                          # 0 until it is saved

    def as_dict(self) -> dict:
        return asdict(self)


class RoomStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._conn: sqlite3.Connection | None = None

    @property
    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # One event loop thread at a time uses it (tests start a new loop thread per connection).
            db = sqlite3.connect(self.path, timeout=5, check_same_thread=False)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(SCHEMA)
            self._conn = db
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # ---- writes ---------------------------------------------------------
    def create_room(self, title: str, code: str, now: int) -> int:
        with self._db as db:
            return db.execute("INSERT INTO room(title, code, created_at) VALUES (?,?,?)", (title, code, now)).lastrowid

    def add_participant(self, room_id: int, name: str, colour: str, token_hash: str, device_hash: str,
                        is_host: bool, now: int) -> int:
        with self._db as db:
            return db.execute(
                "INSERT INTO participant(room_id, name, colour, token_hash, device_hash, is_host, joined_at) "
                "VALUES (?,?,?,?,?,?,?)", (room_id, name, colour, token_hash, device_hash, is_host, now)).lastrowid

    def save(self, room_id: int, kind: str, payload: dict, now: int, *, message: Message | None = None,
             audio: tuple[int, int, int] | None = None) -> int:
        """Store one event with what it changes, all or nothing. Returns its number within the room.
        `audio` is (participant id, stream, last packet no longer needed)."""
        new_id = 0
        with self._db as db:
            if message is not None:
                values = (room_id, message.participant_id, message.started_at, message.ended_at, message.raw,
                          message.text, message.status, message.edited, message.late)
                if message.id:
                    db.execute("UPDATE message SET room_id=?, participant_id=?, started_at=?, ended_at=?, raw=?, "
                               "text=?, status=?, edited=?, late=? WHERE id=?", (*values, message.id))
                else:
                    new_id = db.execute("INSERT INTO message(room_id, participant_id, started_at, ended_at, raw, "
                                        "text, status, edited, late) VALUES (?,?,?,?,?,?,?,?,?)", values).lastrowid
                payload = {**payload, "message": {**message.as_dict(), "id": message.id or new_id}}
            if audio is not None:
                self._set_audio(db, *audio)
            seq = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM event WHERE room_id=?", (room_id,)).fetchone()[0]
            db.execute("INSERT INTO event(room_id, seq, type, payload, at) VALUES (?,?,?,?,?)",
                       (room_id, seq, kind, json.dumps(payload, ensure_ascii=False), now))
        if message is not None and new_id:
            message.id = new_id
        return seq

    def save_audio(self, participant_id: int, stream: int, saved: int) -> None:
        with self._db as db:
            self._set_audio(db, participant_id, stream, saved)

    @staticmethod
    def _set_audio(db: sqlite3.Connection, participant_id: int, stream: int, saved: int) -> None:
        db.execute("UPDATE participant SET audio_stream=?, audio_saved=? WHERE id=?", (stream, saved, participant_id))

    def set_left(self, participant_id: int, at: int | None) -> None:
        with self._db as db:
            db.execute("UPDATE participant SET left_at=? WHERE id=?", (at, participant_id))

    def end_room(self, room_id: int, now: int) -> None:
        with self._db as db:
            db.execute("UPDATE room SET ended_at=?, code=NULL WHERE id=? AND ended_at IS NULL", (now, room_id))

    def delete_room(self, room_id: int) -> None:
        with self._db as db:
            db.execute("DELETE FROM room WHERE id=?", (room_id,))

    # ---- reads ----------------------------------------------------------
    def room(self, room_id: int) -> dict | None:
        row = self._db.execute("SELECT * FROM room WHERE id=?", (room_id,)).fetchone()
        return dict(row) if row else None

    def live_rooms(self) -> list[dict]:
        return [dict(r) for r in self._db.execute("SELECT * FROM room WHERE ended_at IS NULL ORDER BY id")]

    def participants(self, room_id: int) -> list[dict]:
        return [dict(r) for r in self._db.execute("SELECT * FROM participant WHERE room_id=? ORDER BY id", (room_id,))]

    def participant_by_token(self, room_id: int, token_hash: str) -> dict | None:
        row = self._db.execute("SELECT * FROM participant WHERE room_id=? AND token_hash=?",
                               (room_id, token_hash)).fetchone()
        return dict(row) if row else None

    def messages(self, room_id: int) -> list[Message]:
        """In the order they were spoken, without removed ones."""
        rows = self._db.execute(
            "SELECT id, participant_id, started_at, ended_at, raw, text, status, edited, late FROM message "
            "WHERE room_id=? AND status<>'removed' ORDER BY started_at, id", (room_id,))
        return [Message(**{**dict(r), "edited": bool(r["edited"]), "late": bool(r["late"])}) for r in rows]

    def events_after(self, room_id: int, seq: int) -> list[dict]:
        rows = self._db.execute("SELECT seq, type, payload, at FROM event WHERE room_id=? AND seq>? ORDER BY seq",
                                (room_id, seq))
        return [{**json.loads(r["payload"]), "seq": r["seq"], "type": r["type"], "at": r["at"]} for r in rows]

    def last_seq(self, room_id: int) -> int:
        return self._db.execute("SELECT COALESCE(MAX(seq), 0) FROM event WHERE room_id=?", (room_id,)).fetchone()[0]

    def rooms_for_device(self, device_hash: str, everyone: bool = False) -> list[dict]:
        """Newest first. `everyone` lists every session. `is_host` says whether this device created it."""
        where = "" if everyone else \
            "WHERE EXISTS (SELECT 1 FROM participant p WHERE p.room_id=room.id AND p.device_hash=:device)"
        rows = self._db.execute(
            "SELECT id, title, created_at, ended_at, EXISTS (SELECT 1 FROM participant p WHERE p.room_id=room.id "
            f"AND p.is_host AND p.device_hash=:device) AS is_host FROM room {where} ORDER BY id DESC",
            {"device": device_hash})
        return [{**dict(r), "is_host": bool(r["is_host"]), "people": [p["name"] for p in self.participants(r["id"])]}
                for r in rows]
