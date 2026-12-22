from __future__ import annotations

from typing import Literal

from .grammar import match_command

EndpointEvent = Literal["start", "end", "drop"]


class Endpointer:
    """Turns per-frame speech/non-speech flags into utterance boundaries.

    Silence needed to close an utterance is `short_ms` when the latest partial transcript already
    is a canonical command (so commands feel instant), otherwise `long_ms` (tolerates thinking pauses).
    Utterances with less than `min_speech_ms` of speech are reported as "drop" (noise). An utterance is
    also closed at `max_utterance_ms`, so nothing can stay open for ever."""

    def __init__(self, short_ms: int, long_ms: int, min_speech_ms: int, max_utterance_ms: int = 30_000):
        self.short_ms, self.long_ms, self.min_speech_ms = short_ms, long_ms, min_speech_ms
        self.max_ms, self._total_ms = max_utterance_ms, 0
        self._speaking = False
        self._speech_ms = 0
        self._silence_ms = 0
        self._partial_is_command = False

    @property
    def speaking(self) -> bool:
        return self._speaking

    @property
    def silence_ms(self) -> int:
        """Trailing silence of the current (or just ended) utterance."""
        return self._silence_ms

    @property
    def speech_ms(self) -> int:
        return self._speech_ms

    def reset(self) -> None:
        self._speaking = False
        self._speech_ms = self._silence_ms = 0
        self._partial_is_command = False

    def update_partial(self, text: str) -> None:
        self._partial_is_command = bool(text) and match_command(text) is not None

    def feed(self, is_speech: bool, frame_ms: int) -> EndpointEvent | None:
        if not self._speaking:
            if not is_speech:
                return None
            self._speaking, self._speech_ms, self._silence_ms = True, frame_ms, 0
            self._partial_is_command = False
            self._total_ms = frame_ms
            return "start"
        self._total_ms += frame_ms
        if is_speech:
            self._speech_ms += frame_ms
            self._silence_ms = 0
        else:
            self._silence_ms += frame_ms
        limit = self.short_ms if self._partial_is_command else self.long_ms
        if self._silence_ms >= limit or self._total_ms >= self.max_ms:
            self._speaking = False
            return "end" if self._speech_ms >= self.min_speech_ms else "drop"
        return None
