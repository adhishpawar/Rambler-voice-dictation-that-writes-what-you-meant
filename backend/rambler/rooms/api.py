"""HTTP routes for shared sessions. All of them are `async def`, so the store is used from one thread only."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from .export import as_json, as_text
from .manager import MAX_PEOPLE, RoomError, RoomManager, digest

LOCAL = {"localhost", "127.0.0.1", "::1"}
Device = Annotated[str, Header(alias="X-Rambler-Device")]
Auth = Annotated[str, Header()]


class NewRoom(BaseModel):
    title: str = ""
    name: str


class JoinRoom(BaseModel):
    code: str
    name: str


def _name(text: str) -> str:
    name = " ".join(text.split())[:30].strip()
    if not name:
        raise HTTPException(422, "Enter your name.")
    return name


def _device(value: str) -> str:
    if not 8 <= len(value) <= 100:
        raise HTTPException(400, "This browser did not identify itself. Reload the page.")
    return value


def _is_host_machine(request: Request) -> bool:
    """Loopback alone is not enough: a website can point its own name at 127.0.0.1."""
    return request.client is not None and request.client.host in LOCAL and request.url.hostname in LOCAL


def room_routes(manager: RoomManager, public_url: str, missing_key: bool) -> APIRouter:
    api = APIRouter(prefix="/api")
    store = manager.store

    def need_room(room_id: int) -> dict:
        if (room := store.room(room_id)) is None:
            raise HTTPException(404, "This session no longer exists.")
        return room

    def need_host(room_id: int, authorization: str) -> None:
        need_room(room_id)
        p = manager.person(room_id, authorization.removeprefix("Bearer "))
        if not p or not p["is_host"]:
            raise HTTPException(403, "Only the host can do this.")

    @api.get("/info")
    async def info() -> dict:
        return {"public_url": public_url.rstrip("/"), "missing_key": missing_key}

    @api.get("/rooms")
    async def rooms() -> list[dict]:
        out = []
        for live in manager.live.values():
            if live.room.state == "open":
                host = next((p["name"] for p in store.participants(live.room.id) if p["is_host"]), "")
                out.append({"id": live.room.id, "title": live.room.title, "host": host,
                            "started_at": live.room.created_at, "people": len(live.room.people()), "max": MAX_PEOPLE})
        return out

    @api.post("/rooms")
    async def create(body: NewRoom, device: Device = "") -> dict:
        title = " ".join(body.title.split())[:80].strip() or "Untitled session"
        try:
            live, token = await manager.create(title, _name(body.name), _device(device))
        except RoomError as e:
            raise HTTPException(e.status, e.detail) from None
        return {"id": live.room.id, "code": live.room.code, "token": token}

    @api.post("/rooms/join")
    async def join(body: JoinRoom, request: Request, device: Device = "") -> dict:
        address = request.client.host if request.client else ""
        try:
            live, token = await manager.join("".join(body.code.split()), _name(body.name), _device(device), address)
        except RoomError as e:
            raise HTTPException(e.status, e.detail) from None
        return {"id": live.room.id, "token": token}

    @api.get("/history")
    async def history(request: Request, device: Device = "") -> list[dict]:
        rows = store.rooms_for_device(digest(device) if device else "", everyone=_is_host_machine(request))
        return [{"id": r["id"], "title": r["title"], "started_at": r["created_at"], "ended_at": r["ended_at"],
                 "people": r["people"], "is_host": r["is_host"]} for r in rows]

    @api.get("/rooms/{room_id}/transcript")
    async def transcript(room_id: int, request: Request, format: Literal["json", "txt"] = "json", tz: str = "UTC",
                         device: Device = "", authorization: Auth = ""):
        room = need_room(room_id)
        allowed = _is_host_machine(request) or manager.person(room_id, authorization.removeprefix("Bearer ")) or (
            device and any(p["device_hash"] == digest(device) for p in store.participants(room_id)))
        if not allowed:
            raise HTTPException(403, "You can't open this session from this device.")
        return as_json(store, room) if format == "json" else PlainTextResponse(as_text(store, room, tz))

    @api.get("/rooms/{room_id}/stats")
    async def stats(room_id: int, authorization: Auth = "") -> dict:
        need_host(room_id, authorization)
        live = manager.live.get(room_id)
        if live is None:
            raise HTTPException(404, "This session has ended.")
        names = {p["id"]: p["name"] for p in store.participants(room_id)}
        delays = {p["id"]: p["delay_s"] for p in live.room.people()}
        people = [{"name": names.get(pid, ""), "delay_s": delays.get(pid, 0), **sp.stats()}
                  for pid, sp in live.speakers.items()]
        return {"usd": round(sum(p["usd"] for p in people), 6), "speech_s": sum(p["speech_s"] for p in people),
                "people": people}

    @api.delete("/rooms/{room_id}", status_code=204)
    async def delete(room_id: int, authorization: Auth = "") -> Response:
        need_host(room_id, authorization)
        await manager.delete(room_id)
        return Response(status_code=204)

    return api
