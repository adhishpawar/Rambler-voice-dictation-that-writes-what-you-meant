"""ASRAdapter backed by the Gemini Live transcription model (`gemini-3.5-transcribe-live`).

Behaviour verified with scripts/live_probe.py:
  * manual activity detection works (activity_start / activity_end), no model replies are generated;
  * `interim_input_transcription` is the cumulative text of the current utterance;
  * `input_transcription` (final) + `generation_complete` arrive ~300-550 ms after activity_end;
  * VERBATIM mode must be used (SMART runs its own edit commands inside Gemini);
  * the final sometimes drops spoken words the interim still had ("new line", "colon") -> `reconcile`.

Server messages carry no utterance id, so only one utterance is on the wire at a time: whatever is said
while the previous one is still being transcribed is held back and sent once that transcript is in.

Noise (a click, a breath, a fan) gets no answer at all, while real speech has interim text before it ends. So once
Google has all the audio and not one word has come, waiting on would only hold up what is said next. Now and then
the interim text comes but the final never does, not even when asked again; then the interim text is used.
"""
from __future__ import annotations

import asyncio
import collections
import contextvars
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

from .asr_base import AsrEvent
from .problems import Problem, classify
from .usage import UsageTracker

log = logging.getLogger("rambler.asr.gemini")
BYTES_PER_SEC = 16000 * 2
AUDIO_TOKENS_PER_SEC = 25                      # per the pricing page; used for cost estimates only
TEXT_TOKENS_PER_MIN = 175                      # ditto, for the transcript output

# Spoken formatting words Gemini's final transcript may silently drop, and the symbol that would excuse it.
_DROPPABLE = {"new paragraph": "\n", "new line": "\n", "colon": ":"}


def reconcile(last_interim: str, final: str) -> str:
    """Prefer the last interim when the final lost a spoken formatting word the interim still contained."""
    if not last_interim or not final:
        return final or last_interim
    li, lf = last_interim.lower(), final.lower()
    for word, symbol in _DROPPABLE.items():
        if word in li and word not in lf and symbol not in final:
            return last_interim
    return final


_BRACE_TOKENS = {"fullstop": "full stop", "newline": "new line", "newparagraph": "new paragraph",
                 "questionmark": "question mark", "exclamationmark": "exclamation mark"}


def clean_transcript(text: str) -> str:
    """Gemini sometimes marks spoken punctuation as literal `{comma}` / `{fullstop}` tokens (and leaves stray
    braces in interim text). Turn them back into the spoken words so the normal pipeline handles them."""
    def word(m: "re.Match[str]") -> str:
        inner = m.group(1).strip().lower()
        return _BRACE_TOKENS.get(inner.replace(" ", ""), inner)

    text = re.sub(r"\{\s*([^{}]*?)\s*\}", word, text)
    return re.sub(r"\s+", " ", text.replace("{", "").replace("}", "")).strip() if "{" in text or "}" in text \
        else re.sub(r"[ \t]+", " ", text).strip()


class LiveTransport(Protocol):
    """One open Live session. events() yields tuples:
    ("interim", text) | ("final_part", text) | ("done",) | ("usage", tokens_in, tokens_out)."""
    async def send_audio(self, pcm: bytes) -> None: ...
    async def activity_start(self) -> None: ...
    async def activity_end(self) -> None: ...
    def events(self) -> AsyncIterator[tuple]: ...
    async def close(self) -> None: ...


class GeminiLiveASR:
    def __init__(self, transport_factory: Callable[[], Awaitable[LiveTransport]], model: str = "",
                 tracker: UsageTracker | None = None, max_retries: int = 3, backoff_s: float = 0.2,
                 finalize_timeout_s: float = 3.0, chunk_ms: int = 100, session_max_s: float = 540.0,
                 buffer_cap_s: float = 30.0, grace_s: float = 0.15, settle_s: float = 0.5,
                 retry_final: bool = False, quiet_s: float = 2.0, words_s: float = 3.0):
        self._factory, self.model, self.tracker = transport_factory, model, tracker
        self.grace_s, self.settle_s, self.quiet_s, self.words_s = grace_s, settle_s, quiet_s, words_s
        self.retry_final = retry_final          # ask again on a new connection when no transcript comes
        self._busy = False                      # an ended utterance is still waiting for its transcript
        self._held: collections.deque = collections.deque()      # (op, audio, context) said in the meantime
        self._turn_lock = asyncio.Lock()
        self.max_retries, self.backoff_s = max_retries, backoff_s
        self.finalize_timeout_s, self.chunk = finalize_timeout_s, int(chunk_ms * BYTES_PER_SEC / 1000)
        self.session_max_s, self.cap = session_max_s, int(buffer_cap_s * BYTES_PER_SEC)
        self._tr: LiveTransport | None = None
        self._reader: asyncio.Task | None = None
        self._finalizer: asyncio.Task | None = None
        self._q: asyncio.Queue[AsrEvent | None] = asyncio.Queue()
        self._opened_at = 0.0
        self._in_utt = False
        self._awaiting_final = False
        self._closed = False
        self._utt_audio = bytearray()           # whole utterance (for replay after a reconnect + cost)
        self._pending = bytearray()             # audio not yet sent (batched to chunk_ms)
        self._parts: list[str] = []
        self._last_interim = ""
        self._interim_at = 0.0
        self._usage: tuple[int, int] | None = None
        self._done = asyncio.Event()
        self._wake = asyncio.Event()
        self._recover_lock = asyncio.Lock()
        self._failures = 0                      # consecutive; reset only when the session delivers something
        self._t_end = 0.0

    # ---- adapter API ----------------------------------------------------
    async def connect(self) -> None:
        await self._open()

    async def close(self) -> None:
        self._closed = True
        for t in (self._reader, self._finalizer):
            if t:
                t.cancel()
        if self._tr:
            try:
                await self._tr.close()
            except Exception:
                pass
        await self._q.put(None)

    async def activity_start(self) -> None:
        await self._submit("start")

    async def send_audio(self, pcm: bytes) -> None:
        await self._submit("audio", pcm)

    async def activity_end(self) -> None:
        await self._submit("end")

    # ---- one utterance at a time ----------------------------------------
    async def _submit(self, op: str, pcm: bytes = b"") -> None:
        ctx = contextvars.copy_context()             # keeps the cost with the utterance it belongs to
        async with self._turn_lock:
            if self._held or (op == "start" and self._busy):
                self._held.append((op, pcm, ctx))
            else:
                await self._apply(op, pcm, ctx)

    async def _release(self) -> None:
        """The previous transcript is in: send what was held, up to the next utterance that must wait."""
        async with self._turn_lock:
            self._busy = False
            while self._held and not (self._held[0][0] == "start" and self._busy):
                await self._apply(*self._held.popleft())

    async def _apply(self, op: str, pcm: bytes, ctx: contextvars.Context) -> None:
        if op == "start":
            await self._start_utterance()
        elif op == "audio":
            await self._add_audio(pcm)
        else:
            await self._end_utterance(ctx)

    async def _start_utterance(self) -> None:
        if time.monotonic() - self._opened_at >= self.session_max_s and not self._awaiting_final:
            try:
                await self._reopen_quietly()        # Live sessions last ~10 min; renew between utterances
            except Exception as e:                  # noqa: BLE001 - keep the old one; recovery follows if it is dead
                log.warning("could not renew the Live session: %s", e)
        self._utt_audio.clear(); self._pending.clear(); self._parts.clear()
        self._last_interim, self._usage = "", None
        self._in_utt, self._awaiting_final = True, False
        self._done.clear(); self._wake.clear()
        await self._safe(lambda tr: tr.activity_start())

    async def _add_audio(self, pcm: bytes) -> None:
        if not self._in_utt:
            return
        self._utt_audio.extend(pcm)
        if len(self._utt_audio) > self.cap:
            del self._utt_audio[: len(self._utt_audio) - self.cap]
        self._pending.extend(pcm)
        while len(self._pending) >= self.chunk:
            piece = bytes(self._pending[: self.chunk]); del self._pending[: self.chunk]
            await self._safe(lambda tr, p=piece: tr.send_audio(p))

    async def _end_utterance(self, ctx: contextvars.Context) -> None:
        if self._pending:
            piece = bytes(self._pending); self._pending.clear()
            await self._safe(lambda tr: tr.send_audio(piece))
        self._in_utt, self._awaiting_final = False, True
        self._t_end = time.monotonic()
        self._busy = True
        self._done.clear()
        await self._safe(lambda tr: tr.activity_end())
        self._finalizer = asyncio.create_task(self._finalize(), context=ctx)

    async def events(self) -> AsyncIterator[AsrEvent]:
        while True:
            ev = await self._q.get()
            if ev is None:
                return
            yield ev

    # ---- internals ------------------------------------------------------
    async def _open(self) -> None:
        self._tr = await self._factory()
        self._opened_at = time.monotonic()
        self._reader = asyncio.create_task(self._read(self._tr))

    async def _reopen_quietly(self) -> None:
        old, old_reader = self._tr, self._reader
        await self._open()
        if old_reader:
            old_reader.cancel()
        if old:
            try:
                await old.close()
            except Exception:
                pass

    async def _safe(self, op) -> None:
        tr = self._tr
        try:
            assert tr is not None
            await op(tr)
        except Exception as e:                      # noqa: BLE001 - any transport failure triggers recovery
            log.warning("Live send failed: %s", e)
            await self._recover(tr, e)

    async def _read(self, tr: LiveTransport) -> None:
        cause: Exception | None = None
        try:
            async for ev in tr.events():
                kind = ev[0]
                self._failures = 0
                log.debug("live event %s", ev)
                if kind == "interim":
                    self._last_interim, self._interim_at = clean_transcript(ev[1]), time.monotonic()
                    if (self._in_utt or self._awaiting_final) and not self._held:
                        await self._q.put(AsrEvent("partial", self._last_interim))
                elif kind == "final_part":
                    if self._awaiting_final or self._in_utt:
                        self._parts.append(clean_transcript(ev[1]))
                        self._wake.set()
                elif kind == "done":
                    if self._awaiting_final or self._busy:
                        self._done.set()
                        self._wake.set()
                elif kind == "usage":
                    self._usage = (ev[1], ev[2])
        except Exception as e:                      # noqa: BLE001
            log.warning("Live receive failed: %s", e)
            cause = e
        if not self._closed and tr is self._tr:
            await self._recover(tr, cause)

    async def _finalize(self) -> None:
        """Emit the final of the utterance that just ended, then let the next one start."""
        answered = await self._transcript_arrived()
        if not answered and self.retry_final and await self._ask_again():
            answered = await self._transcript_arrived()
        text = reconcile(self._last_interim.strip(), " ".join(p for p in self._parts if p).strip())
        self._awaiting_final = False
        self._record_usage(text)
        await self._q.put(AsrEvent("final", text, complete=answered))
        if self.retry_final and (not answered or (text and not self._parts)):
            await self._ask_again()                 # an answer that still comes must not reach the next utterance
        elif not self._done.is_set() and (self._parts or not answered):     # let its trailing "done" pass first
            try:
                await asyncio.wait_for(self._done.wait(), self.settle_s)
            except asyncio.TimeoutError:
                pass
        await self._release()

    async def _ask_again(self) -> bool:
        """Move to a new connection; if a transcript is still awaited, send its audio once more."""
        async with self._recover_lock:
            if self._closed:
                return False
            try:
                await self._reopen_quietly()
                await self._replay()
                return True
            except Exception as e:                  # noqa: BLE001 - the next send runs the normal recovery
                log.warning("asking again for a transcript failed: %s", e)
                return False

    async def _transcript_arrived(self) -> bool:
        """Wait for `generation_complete`, or `grace_s` after the last transcript part (the done event can
        trail the transcript by ~300 ms). False if nothing came within the overall timeout. Noise counts as
        answered: see the module docstring."""
        t0 = time.monotonic()
        asked, heard_all = None, None                # the transport, and when it had all the audio
        checks: list[asyncio.Task] = []
        try:
            while True:
                if asked is not self._tr:            # also after a reconnect, which sends the audio again
                    asked, heard_all = self._tr, None
                    checks.append(asyncio.create_task(self._delivery(asked)))
                if heard_all is None and checks[-1].done():
                    heard_all = checks[-1].result()
                if heard_all is not None and not self._parts:
                    words = bool(self._last_interim)
                    since = max(heard_all, self._interim_at) if words else heard_all
                    if time.monotonic() - since >= (self.words_s if words else self.quiet_s):
                        log.info("no final text for %.1f s of sound (live words: %s)",
                                 len(self._utt_audio) / BYTES_PER_SEC, words)
                        return True
                remaining = self.finalize_timeout_s - (time.monotonic() - t0)
                if remaining <= 0:
                    log.warning("no transcript within %.1fs", self.finalize_timeout_s)
                    break
                try:
                    await asyncio.wait_for(self._wake.wait(),
                                           min(self.grace_s if self._parts else 0.1, remaining))
                except asyncio.TimeoutError:
                    if self._parts:
                        break                        # transcript is in and nothing more followed
                    continue
                self._wake.clear()
                if self._done.is_set():
                    break
        finally:
            for c in checks:
                c.cancel()
        return bool(self._parts) or self._done.is_set()

    @staticmethod
    async def _delivery(tr: LiveTransport | None) -> float | None:
        """When the other side had received everything sent so far; None if that cannot be known."""
        if tr is None or not hasattr(tr, "delivered"):
            return None
        try:
            await tr.delivered()
        except Exception:                            # noqa: BLE001 - a dead connection is noticed elsewhere
            return None
        return time.monotonic()

    def _record_usage(self, text: str) -> None:
        if not self.tracker:
            return
        secs = len(self._utt_audio) / BYTES_PER_SEC
        tin, tout = self._usage or (round(secs * AUDIO_TOKENS_PER_SEC), max(1, round(secs / 60 * TEXT_TOKENS_PER_MIN)))
        self.tracker.record(self.model, tin, tout, time.monotonic() - self._t_end, True, kind="asr",
                            audio_s=round(secs, 2), estimated=self._usage is None)

    async def _recover(self, failed: LiveTransport | None, cause: Exception | None = None) -> None:
        async with self._recover_lock:
            if self._closed or self._tr is not failed:
                return
            problem: Problem | None = classify(cause) if cause else None
            if problem is None or problem.retryable:          # a bad key or empty quota will not heal by retrying
                await self._q.put(AsrEvent("status", "reconnecting"))
                while self._failures < self.max_retries:
                    self._failures += 1
                    await asyncio.sleep(self.backoff_s * self._failures)
                    try:
                        await self._open()
                        await self._replay()
                        return
                    except Exception as e:                    # noqa: BLE001
                        log.warning("Live reconnect %d/%d failed: %s", self._failures, self.max_retries, e)
                        problem = classify(e)
                        if not problem.retryable:
                            break
            self._closed = True
            await self._q.put(AsrEvent("status", "error", problem=problem))
            await self._q.put(None)

    async def _replay(self) -> None:
        """Re-send the current utterance on the fresh session so no speech is lost."""
        assert self._tr is not None
        if not (self._in_utt or self._awaiting_final):
            return
        self._parts.clear(); self._last_interim = ""
        await self._tr.activity_start()
        # Everything already handed to the transport, i.e. all audio except what is still waiting in
        # `_pending` (that will be sent normally right after recovery returns).
        audio = bytes(self._utt_audio[: len(self._utt_audio) - len(self._pending)])
        for i in range(0, len(audio), self.chunk):
            await self._tr.send_audio(audio[i:i + self.chunk])
        if self._awaiting_final and not self._in_utt:
            await self._tr.activity_end()


# ---- real transport (google-genai) ------------------------------------------------------------
class GenaiLiveTransport:
    def __init__(self, cm, session):
        self._cm, self._session = cm, session

    @classmethod
    async def open(cls, api_key: str, model: str, language: str = "en-US") -> "GenaiLiveTransport":
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        cfg = types.LiveConnectConfig(
            response_modalities=["TEXT"],
            input_audio_transcription=types.AudioTranscriptionConfig(language_codes=[language], mode="VERBATIM"),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)),
        )
        cm = client.aio.live.connect(model=model, config=cfg)
        return cls(cm, await cm.__aenter__())

    async def send_audio(self, pcm: bytes) -> None:
        from google.genai import types
        await self._session.send_realtime_input(audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000"))

    async def activity_start(self) -> None:
        from google.genai import types
        await self._session.send_realtime_input(activity_start=types.ActivityStart())

    async def activity_end(self) -> None:
        from google.genai import types
        await self._session.send_realtime_input(activity_end=types.ActivityEnd())

    async def delivered(self) -> None:
        """Returns once Google has all audio sent so far: the answer to a ping cannot overtake it."""
        await (await self._session._ws.ping())

    async def events(self) -> AsyncIterator[tuple]:
        while True:                                  # receive() may end after a turn; re-enter it
            async for msg in self._session.receive():
                for ev in map_message(msg):
                    yield ev

    async def close(self) -> None:
        await self._cm.__aexit__(None, None, None)


def map_message(msg) -> list[tuple]:
    """Translate one Live server message into transport events. Model-generated content is ignored."""
    out: list[tuple] = []
    sc = getattr(msg, "server_content", None)
    if sc:
        if getattr(sc, "interim_input_transcription", None):
            out.append(("interim", sc.interim_input_transcription.text or ""))
        if getattr(sc, "input_transcription", None):
            out.append(("final_part", sc.input_transcription.text or ""))
        if getattr(sc, "generation_complete", None) or getattr(sc, "turn_complete", None):
            out.append(("done",))
    um = getattr(msg, "usage_metadata", None)
    if um:
        out.append(("usage", getattr(um, "prompt_token_count", 0) or 0, getattr(um, "response_token_count", 0) or 0))
    return out


def make_gemini_asr(api_key: str, model: str, tracker: UsageTracker | None = None, **options) -> GeminiLiveASR:
    """`options` are GeminiLiveASR's timing settings."""
    return GeminiLiveASR(lambda: GenaiLiveTransport.open(api_key, model), model=model, tracker=tracker,
                         **options)
