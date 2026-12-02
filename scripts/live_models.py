"""Find which Gemini Live model names this API key can open a session with.
Usage: python scripts/live_models.py [model ...]"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

from rambler.config import get_settings  # noqa: E402

CANDIDATES = [
    "gemini-live-2.5-flash-native-audio",
    "gemini-2.5-flash-native-audio-preview-12-2025",
    "gemini-2.5-flash-native-audio-preview-09-2025",
    "gemini-live-2.5-flash-preview",
    "gemini-live-2.5-flash",
    "gemini-2.0-flash-live-001",
    "gemini-3.1-flash-live-preview",
    "gemini-3.5-flash-live",
    "gemini-3.5-flash-live-preview",
    "gemini-live-3.5-flash",
    "gemini-3-flash-live-preview",
    "gemini-3.1-flash-live",
]


async def try_model(client, model: str) -> str:
    cfg = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        input_audio_transcription=types.AudioTranscriptionConfig(),
    )
    try:
        async with client.aio.live.connect(model=model, config=cfg):
            return "OK"
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {str(e)[:140]}"


async def main():
    client = genai.Client(api_key=get_settings().gemini_api_key)
    for m in sys.argv[1:] or CANDIDATES:
        print(f"{m:55} {await asyncio.wait_for(try_model(client, m), 20)}")


asyncio.run(main())
