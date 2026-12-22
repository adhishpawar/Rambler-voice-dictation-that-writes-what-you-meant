"""Voice activity detection behind a tiny interface (is_speech(frame) -> bool).

EnergyVAD is the dependency-free default. A Silero-ONNX implementation can be dropped in later
without touching the endpointer or server."""
from __future__ import annotations

import collections
from typing import Protocol

import numpy as np


class VAD(Protocol):
    def is_speech(self, frame: bytes) -> bool: ...


class EnergyVAD:
    """RMS threshold relative to the background level of the last `window_s` seconds.

    The floor is a low percentile of recent frame loudness, taken over every frame: pauses between words and
    sentences keep it low while someone talks, and steady noise becomes the floor once it has filled the
    window, even if it was first taken for speech. Sound with no dip at all for longer than the window is
    therefore treated as noise."""

    def __init__(self, min_rms: float = 200.0, ratio: float = 3.0, window_s: float = 8.0,
                 percentile: float = 0.05, max_initial_floor: float = 600.0, frame_ms: int = 30):
        self.min_rms, self.ratio, self.percentile = min_rms, ratio, percentile
        self.max_initial_floor = max_initial_floor
        self._size = int(window_s * 1000 / frame_ms)
        self._recent: collections.deque[float] = collections.deque(maxlen=self._size)

    def is_speech(self, frame: bytes) -> bool:
        x = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
        if x.size == 0:
            return False
        rms = float(np.sqrt(np.mean(x * x)))
        if not self._recent:       # nothing heard yet: assume the first frame is background, within limits
            self._recent.extend([min(rms, self.max_initial_floor)] * self._size)
        self._recent.append(rms)
        floor = sorted(self._recent)[int(self._size * self.percentile)]
        return rms > max(self.min_rms, self.ratio * floor)
