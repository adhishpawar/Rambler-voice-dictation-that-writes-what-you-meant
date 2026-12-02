from __future__ import annotations

import asyncio
import collections
import logging
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from .asr_base import ASRAdapter
from .config import get_settings
from .endpointer import Endpointer
from .processor import ContentProcessor
from .session import Session
from .usage import UsageTracker
from .vad import VAD, EnergyVAD

log = logging.getLogger("rambler.server")
PREROLL_FRAMES = 10                      # ~300 ms of audio kept so the first syllable is not clipped


def _make_default_asr(tracker: UsageTracker) -> Callable[[], ASRAdapter]:
    def make() -> ASRAdapter:
        s = get_settings()
        if s.asr_backend == "gemini_live":
            from .asr_gemini import make_gemini_asr
            return make_gemini_asr(s.gemini_api_key, s.live_model, tracker)
        if s.asr_backend == "whisper":
            from .asr_whisper import WhisperRemoteASR
            return WhisperRemoteASR(s.whisper_url)
        raise RuntimeError(f"unsupported ASR_BACKEND={s.asr_backend!r}")
    return make


def _make_default_processor(tracker: UsageTracker) -> Callable[[], ContentProcessor]:
    def make() -> ContentProcessor:
        from .llm import GeminiClient, LLMRouter
        s = get_settings()
        return ContentProcessor(LLMRouter(GeminiClient(s.gemini_api_key, s.cleanup_model, tracker)))
    return make


def create_app(asr_factory: Callable[[], ASRAdapter] | None = None,
               processor_factory: Callable[[], ContentProcessor] | None = None,
               vad_factory: Callable[[], VAD] = EnergyVAD,
               tracker: UsageTracker | None = None) -> FastAPI:
    s = get_settings()
    tracker = tracker or UsageTracker(s.usage_log, s.price_in_per_m, s.price_out_per_m)
    asr_factory = asr_factory or _make_default_asr(tracker)
    processor_factory = processor_factory or _make_default_processor(tracker)
    app = FastAPI(title="Rambler")

    @app.get("/usage")
    def usage() -> dict:
        return tracker.totals()

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        send_lock = asyncio.Lock()

        async def send(msg: dict) -> None:
            async with send_lock:
                await ws.send_json(msg)

        session = Session(processor_factory(), send)
        asr, vad = asr_factory(), vad_factory()
        ep = Endpointer(s.short_silence_ms, s.long_silence_ms, s.min_speech_ms)
        preroll: collections.deque[bytes] = collections.deque(maxlen=PREROLL_FRAMES)
        modes: collections.deque[bool] = collections.deque()      # command-mode flag per utterance
        state = {"listening": False, "command_mode": False, "drops": 0}
        pump: asyncio.Task | None = None

        async def pump_events() -> None:
            async for ev in asr.events():
                if ev.kind == "partial":
                    ep.update_partial(ev.text)
                    await session.on_partial(ev.text)
                elif ev.kind == "final":
                    if state["drops"]:
                        state["drops"] -= 1
                        continue
                    session.set_command_mode(modes.popleft() if modes else state["command_mode"])
                    await session.on_final(ev.text)
                elif ev.kind == "status":
                    await send({"type": "status", "value": ev.text, "detail": ""})

        async def end_utterance(dropped: bool) -> None:
            if dropped:
                state["drops"] += 1
                if modes:
                    modes.pop()
            await asr.activity_end()

        async def on_audio(frame: bytes) -> None:
            if not state["listening"]:
                return
            frame_ms = max(1, len(frame) // 32)                    # PCM16 @ 16 kHz = 32 bytes/ms
            ev = ep.feed(vad.is_speech(frame), frame_ms)
            preroll.append(frame)
            if ev == "start":
                modes.append(state["command_mode"])
                await asr.activity_start()
                for f in list(preroll):
                    await asr.send_audio(f)
                preroll.clear()
            elif ep.speaking or ev in ("end", "drop"):
                await asr.send_audio(frame)
                preroll.clear()
            if ev == "end":
                await end_utterance(False)
            elif ev == "drop":
                await end_utterance(True)

        async def on_control(msg: dict) -> None:
            nonlocal pump
            kind = msg.get("type")
            if kind == "start" and not state["listening"]:
                try:
                    await asr.connect()
                except Exception as e:
                    log.warning("ASR connect failed: %s", e)
                    detail = ("speech service not running - start it with: python -m asr_service.server"
                              if isinstance(e, OSError) and s.asr_backend == "whisper"
                              else f"speech service unavailable ({type(e).__name__})")
                    await send({"type": "status", "value": "error", "detail": detail})
                    return
                pump = asyncio.create_task(pump_events())
                state["listening"] = True
                await send({"type": "status", "value": "listening", "detail": ""})
            elif kind == "stop" and state["listening"]:
                state["listening"] = False
                if ep.speaking:
                    ep.reset()
                    await asr.activity_end()
                preroll.clear()
            elif kind == "undo":
                await session.undo()
            elif kind == "command_mode":
                state["command_mode"] = bool(msg.get("on"))

        try:
            while True:
                m = await ws.receive()
                if m["type"] == "websocket.disconnect":
                    break
                if m.get("bytes") is not None:
                    await on_audio(m["bytes"])
                elif m.get("text") is not None:
                    import json
                    await on_control(json.loads(m["text"]))
        except WebSocketDisconnect:
            pass
        finally:
            if pump:
                pump.cancel()
            try:
                await asr.close()
            except Exception:
                pass
            await session.close()

    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return app


app = create_app()
