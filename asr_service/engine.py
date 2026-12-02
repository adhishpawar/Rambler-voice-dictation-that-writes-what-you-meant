"""faster-whisper backed Transcriber."""
from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger("asr_service")

# Nudges Whisper toward punctuated, capitalised English output.
DEFAULT_PROMPT = "Hello, how are you? I'm fine. Let's meet at 5 pm on Friday, okay?"


class FasterWhisperTranscriber:
    def __init__(self, model_size: str = "small.en", device: str = "auto",
                 compute_type: str = "auto", initial_prompt: str | None = DEFAULT_PROMPT):
        from faster_whisper import WhisperModel
        try:
            self.model = WhisperModel(model_size, device=device, compute_type=compute_type)
        except Exception as e:
            if device in ("cuda", "auto"):
                log.warning("GPU load failed (%s); falling back to CPU int8", e)
                self.model = WhisperModel(model_size, device="cpu", compute_type="int8")
            else:
                raise
        self.initial_prompt = initial_prompt

    def transcribe(self, pcm: bytes, final: bool) -> str:
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _ = self.model.transcribe(
            audio, language="en", beam_size=5 if final else 1,
            condition_on_previous_text=False, vad_filter=False,
            initial_prompt=self.initial_prompt, no_speech_threshold=0.6)
        return " ".join(s.text.strip() for s in segments).strip()

    def warmup(self) -> None:
        self.transcribe(np.zeros(16000, dtype=np.int16).tobytes(), True)
