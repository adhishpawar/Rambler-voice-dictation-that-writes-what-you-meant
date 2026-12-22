"""Transcripts as data and as plain text."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .store import RoomStore


def as_json(store: RoomStore, room: dict) -> dict:
    return {"id": room["id"], "title": room["title"], "started_at": room["created_at"], "ended_at": room["ended_at"],
            "people": [{k: p[k] for k in ("id", "name", "colour")} for p in store.participants(room["id"])],
            "messages": [m.as_dict() for m in store.messages(room["id"])]}


def _zone(name: str) -> tuple[str, ZoneInfo | timezone]:
    try:
        return name, ZoneInfo(name)
    except (ValueError, OSError, KeyError):          # unknown, malformed or a directory
        return "UTC", timezone.utc


def as_text(store: RoomStore, room: dict, tz: str) -> str:
    zone_name, zone = _zone(tz)
    names = {p["id"]: p["name"] for p in store.participants(room["id"])}
    start = room["created_at"]

    def local(ms: int) -> datetime:
        return datetime.fromtimestamp(ms / 1000, zone)

    lines = [room["title"], f"{local(start):%Y-%m-%d %H:%M} ({zone_name})", "People: " + ", ".join(names.values()), ""]
    for m in store.messages(room["id"]):
        text = " ".join(m.text.split())
        if m.status == "gap":
            text = f"(about {round((m.ended_at - m.started_at) / 1000)} s of speech missing)"
        elif m.status == "failed":
            text = f"{text} (part may be missing)" if text else "(speech not transcribed)"
        elif m.status == "speaking":
            continue
        s = max(0, m.started_at - start) // 1000
        lines.append(f"[{local(m.started_at):%H:%M:%S} | {s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}] "
                     f"{names.get(m.participant_id, 'Unknown')}: {text}")
    return "\n".join(lines) + "\n"
