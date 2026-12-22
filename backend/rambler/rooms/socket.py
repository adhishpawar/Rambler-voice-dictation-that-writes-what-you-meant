"""The live connection of one device to a shared session."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..problems import MISSING_KEY
from .manager import Live, RoomError, RoomManager
from .room import Outbox, as_wire

log = logging.getLogger("rambler.rooms")
HELLO_S, ACK_S = 10.0, 0.5
SILENT_S = 100.0                             # pages ping every 30 s, hidden ones about once a minute
UNAUTHORIZED, FOREIGN, NOT_FOUND, REPLACED, SEAT_TAKEN = 4401, 4403, 4404, 4409, 4410
SILENT, TRY_AGAIN = 4408, 1013               # the page connects again after these


def same_origin(ws: WebSocket) -> bool:
    """Browsers send the page's origin; a page from another site must not use this server."""
    origin = ws.headers.get("origin")
    return origin is None or urlsplit(origin).netloc == ws.headers.get("host")


def _number(value) -> int | None:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return int(value) if ok and abs(value) < 2 ** 53 else None


async def _receive(ws: WebSocket) -> bytes | dict:
    """Audio, or a control message ({} if it makes no sense)."""
    m = await ws.receive()
    if m["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(m.get("code", 1000))
    if m.get("bytes") is not None:
        return m["bytes"]
    try:
        msg = json.loads(m.get("text") or "")
    except ValueError:
        return {}
    return msg if isinstance(msg, dict) else {}


def room_socket(manager: RoomManager, missing_key: bool) -> APIRouter:
    api = APIRouter()

    def pong(msg: dict) -> dict:
        return {"type": "pong", "t": _number(msg.get("t")), "server_ms": manager.now()}

    async def greet(ws: WebSocket) -> dict | None:
        """Answers clock questions until the device says who it is."""
        while True:
            msg = await _receive(ws)
            if isinstance(msg, bytes):
                return None
            if msg.get("type") == "ping":
                await ws.send_json(pong(msg))
            elif msg.get("type") == "hello":
                return msg

    def welcome(live: Live, p: dict, next_audio: int, last_event: int | None) -> dict:
        room = live.room
        msg = {"type": "welcome", "me": {"id": p["id"], "name": p["name"], "is_host": bool(p["is_host"])},
               "room": {"id": room.id, "title": room.title, "code": room.code, "started_at": room.created_at},
               "next_audio": next_audio, "last_event": room.last_seq,
               "everyone": [{k: x[k] for k in ("id", "name", "colour")} for x in manager.store.participants(room.id)]}
        if last_event is not None and 0 <= last_event <= room.last_seq:
            msg["events"] = [w for e in manager.store.events_after(room.id, last_event) if (w := as_wire(e))]
        else:
            msg["messages"] = [m.as_dict() for m in manager.store.messages(room.id)]
        return msg

    async def send_all(ws: WebSocket, box: Outbox) -> None:
        while (msg := await box.next()) is not None:
            await ws.send_json(msg)
        await ws.close(TRY_AGAIN if box.overflowed else box.close_code or 1000)

    async def confirm(box: Outbox, speaker) -> None:
        last = None
        while True:
            try:
                acks = speaker.take_acks()
            except Exception:                            # noqa: BLE001 - e.g. a locked database: try again
                log.exception("the audio position could not be stored")
                acks = None
            if acks and acks != last:
                last = acks
                box.push({"type": "ack", **acks})
            await asyncio.sleep(ACK_S)

    async def control(live: Live, p: dict, box: Outbox, msg: dict) -> None:
        kind, pid, room = msg.get("type"), p["id"], live.room
        if kind == "ping":
            box.push(pong(msg))
        elif kind == "clock" and (origin := _number(msg.get("origin_ms"))) is not None:
            live.speakers[pid].set_origin(origin)
        elif kind == "mute" and isinstance(msg.get("on"), bool):
            if not msg["on"] and missing_key:
                box.push(MISSING_KEY.message(blocking=True))
            elif room.is_muted(pid) != msg["on"]:
                room.set_person(pid, muted=msg["on"])
                await room.log("muted", pid, on=msg["on"])
        elif kind == "edit" and isinstance(msg.get("text"), str) and _number(msg.get("message_id")) is not None:
            if not await room.edit(pid, int(msg["message_id"]), msg["text"]):
                box.push({"type": "error", "detail": "That message can't be changed."})
        elif kind == "leave":
            await manager.leave(live, pid)
        elif kind == "end":
            if p["is_host"]:
                await manager.end(room.id)
            else:
                box.push({"type": "error", "detail": "Only the host can end the session."})

    @api.websocket("/api/rooms/{room_id}/ws")
    async def connect(ws: WebSocket, room_id: int) -> None:
        await ws.accept()
        if not same_origin(ws):
            return await ws.close(FOREIGN)
        if room_id not in manager.live:
            return await ws.close(NOT_FOUND)
        try:
            hello = await asyncio.wait_for(greet(ws), HELLO_S)
        except asyncio.TimeoutError:                     # e.g. a phone that was locked meanwhile
            return await ws.close(SILENT)
        except WebSocketDisconnect:
            return None
        token, stream = (hello or {}).get("token"), _number((hello or {}).get("stream"))
        p = manager.person(room_id, token) if isinstance(token, str) else None
        if p is None or stream is None:
            return await ws.close(UNAUTHORIZED)
        live = manager.live.get(room_id)
        if live is None or live.room.state == "ended":
            return await ws.close(NOT_FOUND)
        if live.room.state != "open" or live.ending:
            return await ws.close(TRY_AGAIN)              # the transcript is ready in a moment
        try:
            await manager.take_seat(live, p)
        except RoomError as e:
            await ws.send_json({"type": "error", "detail": e.detail})
            return await ws.close(SEAT_TAKEN)

        # No await from here to the end of the block: nothing can be missed between the welcome and the updates.
        pid, room, speaker = p["id"], live.room, live.speakers[p["id"]]
        if old := live.boxes.get(pid):
            room.detach(old)
            old.close(REPLACED)
        box = live.boxes[pid] = room.attach(pid)
        live.offline_since.pop(pid, None)
        saved = None if p["audio_stream"] is None else (p["audio_stream"], p["audio_saved"])
        new_page = stream != speaker.stream
        origin = _number(hello.get("origin_ms"))
        next_audio = speaker.open(stream, manager.now() if origin is None else origin, saved)
        speaker.connected = True
        speaker.on_problem = lambda problem: box.push(problem.message())
        box.push(welcome(live, p, next_audio, _number(hello.get("last_event"))))
        room.set_person(pid, connected=True, **({"muted": True} if new_page else {}))
        box.push({"type": "people", "people": room.people()})

        tasks = [asyncio.create_task(send_all(ws, box)), asyncio.create_task(confirm(box, speaker))]
        silent = False
        try:
            while True:
                msg = await asyncio.wait_for(_receive(ws), SILENT_S)
                if live.boxes.get(pid) is not box:       # replaced, left or ended: only wait for the close
                    continue
                if isinstance(msg, bytes):
                    speaker.receive(msg)
                else:
                    await control(live, p, box, msg)
        except asyncio.TimeoutError:                     # a frozen page; its browser still keeps the socket open
            silent = True
        except (WebSocketDisconnect, RuntimeError):      # RuntimeError: we have closed it ourselves
            pass
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            room.detach(box)
            if live.boxes.get(pid) is box:
                del live.boxes[pid]
                live.offline_since[pid] = live.empty_since = manager.now()
                speaker.connected = False
                room.set_person(pid, connected=False, silent=False, delay_s=0)
        if silent:
            with contextlib.suppress(RuntimeError):
                await ws.close(SILENT)

    return api
