# Amendments to v1 design (decided 2026-12-02, Adhish)

These override the original spec/plan where they conflict.

1. **ASR is a local faster-whisper service behind an adapter.** `asr_base.ASRAdapter` (connect/close/send_audio/
   activity_start/activity_end/events) is the only thing the Session/server see. Implementations:
   `asr_whisper.WhisperRemoteASR` (WS client to the separate `asr_service/`), `asr_gemini.GeminiLiveASR` (optional,
   later). `asr_service/` is its own process (faster-whisper, CUDA on the RTX 3050 Ti): receives PCM16 + utterance
   start/end, emits `partial` (re-decode of the growing utterance buffer every ~500 ms) and `final` (decode on end).
   Task 0 (Gemini Live probe) is demoted to optional; Task 10 is replaced by the adapter + Whisper service.
2. **Gemini is still used for cleanup LLM.** Every call is logged to `usage.jsonl` (timestamp, model, input/output
   tokens, est. USD from `PRICE_*` settings) via `usage.UsageTracker`; `/usage` endpoint reports totals.
3. **`scratch that` removes the last utterance** (new op `RemoveLastUtterance`); `undo` (+ the Undo button) still reverts
   the last op of any kind. `undo that` / `undo` map to `Undo`.
4. **Latency target stays 400 ms** for commands, measured end-of-speech → doc update (Task 14 measures exactly this).
   With the Whisper adapter the endpointer matches commands on the latest partial, so the final decode is the only
   remaining wait.
5. **Hold-for-command** also bound to a keyboard key (hold `Space` outside text fields / `Ctrl`).
6. **VAD** was planned as Silero ONNX via `onnxruntime` (no torch). **Not implemented:** the project ships `EnergyVAD`
   (an RMS threshold) behind the same `VAD` interface; Silero can be dropped in later.
8. **ASR default is Gemini Live** (`gemini-3.5-transcribe-live`), decided later by Adhish ("use Gemini"); the Whisper
   service stays as an optional backend (`ASR_BACKEND=whisper`) and has only been tested with a fake transcriber.
9. **No "hold for command" button** (removed by Adhish); the server-side command mode still exists but nothing sets it.
7. Fix: Task 9 test helper must call `feed` per frame.
