"""Voice activity detection behind a tiny interface (is_speech(frame) -> bool).

EnergyVAD is the dependency-free default. A Silero-ONNX implementation can be dropped in later
without touching the endpointer or server."""
from __future__ import annotations

from typing import Protocol

import numpy as np


class VAD(Protocol):
    def is_speech(self, frame: bytes) -> bool: ...


class EnergyVAD:
    """RMS threshold relative to a slowly adapting noise floor."""

    def __init__(self, min_rms: float = 400.0, ratio: float = 3.0, floor_alpha: float = 0.05):
        self.min_rms, self.ratio, self.alpha = min_rms, ratio, floor_alpha
        self.floor = 100.0

    def is_speech(self, frame: bytes) -> bool:
        x = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
        if x.size == 0:
            return False
        rms = float(np.sqrt(np.mean(x * x)))
        speech = rms > max(self.min_rms, self.ratio * self.floor)
        if not speech:
            self.floor = (1 - self.alpha) * self.floor + self.alpha * rms
        return speech
