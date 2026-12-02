"""Probe Gemini Live transcription behaviour with WAV clips (16 kHz mono PCM16).
Usage: python scripts/live_probe.py [--mode VERBATIM|SMART] [clip.wav ...]   (default: scripts/wavs/*.wav)
Prints every transcription event with its time relative to activity_end."""
import argparse
import asyncio
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

from rambler.config import get_settings  # noqa: E402

MODEL = "gemini-3.5-transcribe-live"
CHUNK_MS = 100


async def probe(client, path: Path, mode: str) -> None:
    with wave.open(str(path)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2, "need 16k mono PCM16"
        pcm = w.readframes(w.getnframes())
    cfg = types.LiveConnectConfig(
        response_modalities=["TEXT"],
        input_audio_transcription=types.AudioTranscriptionConfig(language_codes=["en-US"], mode=mode),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)),
    )
    print(f"\n=== {path.name} ({len(pcm) / 32000:.1f}s audio, mode={mode})")
    async with client.aio.live.connect(model=MODEL, config=cfg) as session:
        t_end = {"t": None}

        async def reader():
            async for msg in session.receive():
                now = time.monotonic()
                rel = f"{(now - t_end['t']) * 1000:+7.0f}ms" if t_end["t"] else "   (live)"
                sc = msg.server_content
                if sc:
                    if sc.interim_input_transcription:
                        print(f"{rel} interim : {sc.interim_input_transcription.text!r}")
                    if sc.input_transcription:
                        print(f"{rel} FINAL   : {sc.input_transcription.text!r}")
                    if sc.model_turn:
                        print(f"{rel} model_turn (generated!): {sc.model_turn}")
                    if sc.generation_complete:
                        print(f"{rel} generation_complete")
                    if sc.turn_complete:
                        print(f"{rel} turn_complete")
                        return
                if msg.usage_metadata:
                    print(f"{rel} usage: {msg.usage_metadata}")

        task = asyncio.create_task(reader())
        await session.send_realtime_input(activity_start=types.ActivityStart())
        step = 32 * CHUNK_MS
        for i in range(0, len(pcm), step):
            await session.send_realtime_input(audio=types.Blob(data=pcm[i:i + step], mime_type="audio/pcm;rate=16000"))
            await asyncio.sleep(CHUNK_MS / 1000)              # real-time pacing
        t_end["t"] = time.monotonic()
        await session.send_realtime_input(activity_end=types.ActivityEnd())
        try:
            await asyncio.wait_for(task, 12)
        except asyncio.TimeoutError:
            print("   (no turn_complete within 12 s)")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="VERBATIM")
    ap.add_argument("clips", nargs="*")
    a = ap.parse_args()
    clips = [Path(c) for c in a.clips] or sorted((Path(__file__).parent / "wavs").glob("*.wav"))
    client = genai.Client(api_key=get_settings().gemini_api_key, http_options={"api_version": "v1beta"})
    for c in clips:
        await probe(client, c, a.mode)


asyncio.run(main())
