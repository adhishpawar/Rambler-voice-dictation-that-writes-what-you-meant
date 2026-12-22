"""ASR adapter contract. The Session/server only ever see this; engines are swappable."""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal, Protocol

from .problems import Problem


@dataclass(frozen=True)
class AsrEvent:
    kind: Literal["partial", "final", "status"]
    text: str            # partial/final: transcript; status: "reconnecting" | "error"
    problem: Problem | None = field(default=None, compare=False)      # why, for status "error"
    complete: bool = field(default=True, compare=False)     # final: False if (some of) the words never arrived


class ASRAdapter(Protocol):
    async def connect(self) -> None: ...
    async def close(self) -> None: ...
    async def send_audio(self, pcm: bytes) -> None: ...          # PCM16 mono 16 kHz
    async def activity_start(self) -> None: ...
    async def activity_end(self) -> None: ...                    # a `final` follows, even if empty
    def events(self) -> AsyncIterator[AsrEvent]: ...
