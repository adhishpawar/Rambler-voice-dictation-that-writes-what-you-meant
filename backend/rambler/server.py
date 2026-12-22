from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from .asr_base import ASRAdapter
from .config import get_settings
from .problems import MISSING_KEY, classify
from .processor import ContentProcessor
from .runs import Run
from .session import Session
from .speech import SpeechEvent, SpeechPipeline
from .usage import UsageTracker
from .vad import VAD, EnergyVAD

log = logging.getLogger("rambler.server")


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
        run: Run | None = None
        state = {"listening": False, "command_mode": False}

        async def on_speech(ev: SpeechEvent) -> None:
            if ev.kind == "partial":
                await session.on_partial(ev.text)
            elif ev.kind == "ignored" and ev.utt:
                await session.report_ignored(ev.utt, ev.text)
            elif ev.kind == "final":
                session.set_command_mode(ev.utt.command_mode if ev.utt else state["command_mode"])
                await session.on_final(ev.text, ev.utt)
            elif ev.kind == "status":
                if ev.text == "error":                 # the run is over; the next Dictate reconnects
                    state["listening"] = False
                    if run:
                        run.request_stop()
                        await send(run.snapshot())
                    if ev.problem:
                        await send(ev.problem.message())
                await send({"type": "status", "value": ev.text, "detail": ev.problem.title if ev.problem else ""})

        speech = SpeechPipeline(asr_factory, vad_factory(), on_speech, short_ms=s.short_silence_ms,
                                long_ms=s.long_silence_ms, min_speech_ms=s.min_speech_ms, commands=True)

        if missing_key:
            await send(MISSING_KEY.message(blocking=True))

        async def on_control(msg: dict) -> None:
            nonlocal run
            kind = msg.get("type")
            if kind == "start" and missing_key:
                await send(MISSING_KEY.message(blocking=True))
                await send({"type": "status", "value": "error", "detail": MISSING_KEY.title})
            elif kind == "start" and not state["listening"]:
                new_run = Run(tracker, s.usd_inr)
                try:
                    await speech.start(new_run)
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
                run = new_run
                state["listening"] = True
                await send({"type": "status", "value": "listening", "detail": ""})
                await send(run.snapshot())
            elif kind == "stop" and state["listening"]:
                state["listening"] = False
                await speech.finish()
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
                    if state["listening"]:
                        await speech.feed(m["bytes"], command_mode=state["command_mode"])
                elif m.get("text") is not None:
                    await on_control(json.loads(m["text"]))
        except WebSocketDisconnect:
            pass
        finally:
            await speech.close()
            await session.close()

    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    return app


app = create_app()
