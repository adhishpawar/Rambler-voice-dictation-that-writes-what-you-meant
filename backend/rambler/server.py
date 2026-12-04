from __future__ import annotations

import asyncio
import collections
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from .asr_base import ASRAdapter
from .config import get_settings
from .endpointer import Endpointer
from .problems import MISSING_KEY, classify
from .processor import ContentProcessor
from .runs import Run, Utterance
from .session import Session
from .usage import UsageTracker, current_utterance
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
    tracker = tracker or UsageTracker(s.usage_log, json.loads(s.prices_json) if s.prices_json else None)
    needs_key = processor_factory is None or (asr_factory is None and s.asr_backend == "gemini_live")
    missing_key = needs_key and not s.gemini_api_key
    if missing_key:
        log.warning("GEMINI_API_KEY is not set: dictation is disabled until it is added to .env")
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
        utts: collections.deque[Utterance] = collections.deque()  # awaiting their final transcript
        run: Run | None = None
        state = {"listening": False, "command_mode": False}
        pump: asyncio.Task | None = None

        if missing_key:
            await send(MISSING_KEY.message(blocking=True))

        async def pump_events(source: ASRAdapter) -> None:
            async for ev in source.events():
                if ev.kind == "partial":
                    ep.update_partial(ev.text)
                    await session.on_partial(ev.text)
                elif ev.kind == "final":
                    utt = utts.popleft() if utts else None
                    if utt and utt.dropped:
                        await session.report_ignored(utt, ev.text)
                        continue
                    session.set_command_mode(utt.command_mode if utt else state["command_mode"])
                    await session.on_final(ev.text, utt)
                elif ev.kind == "status":
                    if ev.text == "error":
                        await abandon_asr()
                        if ev.problem:
                            await send(ev.problem.message())
                    await send({"type": "status", "value": ev.text, "detail": ev.problem.title if ev.problem else ""})

        async def abandon_asr() -> None:
            """The speech connection is gone for good: close the run; the next Dictate reconnects."""
            nonlocal pump, asr
            state["listening"] = False
            ep.reset()
            while utts:
                await session.report_ignored(utts.popleft(), "")
            if run:
                run.request_stop()
                await send(run.snapshot())
            pump, asr = None, asr_factory()

        async def end_utterance(dropped: bool) -> None:
            utt = utts[-1] if utts else None
            if utt:
                utt.dropped = dropped
                utt.speech_end = time.monotonic() - ep.silence_ms / 1000
            token = current_utterance.set(utt)          # the ASR cost of this audio belongs to it
            try:
                await asr.activity_end()
            finally:
                current_utterance.reset(token)

        async def on_audio(frame: bytes) -> None:
            if not state["listening"] or run is None:
                return
            frame_ms = max(1, len(frame) // 32)                    # PCM16 @ 16 kHz = 32 bytes/ms
            ev = ep.feed(vad.is_speech(frame), frame_ms)
            preroll.append(frame)
            if ev == "start":
                utt = run.new_utterance()
                utt.command_mode = state["command_mode"]
                utts.append(utt)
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
            nonlocal pump, run
            kind = msg.get("type")
            if kind == "start" and missing_key:
                await send(MISSING_KEY.message(blocking=True))
                await send({"type": "status", "value": "error", "detail": MISSING_KEY.title})
            elif kind == "start" and not state["listening"]:
                if pump is None:                       # one speech connection per socket
                    try:
                        await asr.connect()
                    except Exception as e:
                        log.warning("ASR connect failed: %s", e)
                        if isinstance(e, OSError) and s.asr_backend == "whisper":
                            detail = "speech service not running - start it with: python -m asr_service.server"
                        else:
                            problem = classify(e)
                            await send(problem.message())
                            detail = problem.title
                        await send({"type": "status", "value": "error", "detail": detail})
                        return
                    pump = asyncio.create_task(pump_events(asr))
                run = Run(tracker, s.usd_inr)
                ep.reset()
                preroll.clear()
                state["listening"] = True
                await send({"type": "status", "value": "listening", "detail": ""})
                await send(run.snapshot())
            elif kind == "stop" and state["listening"]:
                state["listening"] = False
                if ep.speaking:
                    await end_utterance(False)
                    ep.reset()
                preroll.clear()
                if run:
                    run.request_stop()
                    await send(run.snapshot())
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
