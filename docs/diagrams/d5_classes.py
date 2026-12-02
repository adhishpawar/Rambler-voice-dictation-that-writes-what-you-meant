from matplotlib.patches import FancyBboxPatch, Rectangle

from lib import INK, MUTED, PAL, Canvas

LH = 22.5
MONO = dict(family="DejaVu Sans Mono")


def cls(c, store, key, x, y, w, name, stereo, fields, methods, kind):
    fc, ec = PAL[kind]
    hh = 50 if stereo else 36
    fh = len(fields) * LH + 14 if fields else 0
    mh = len(methods) * LH + 14 if methods else 0
    h = hh + fh + mh
    c.ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=9", fc="#FFFFFF", ec=ec, lw=2.2, zorder=2))
    c.ax.add_patch(FancyBboxPatch((x, y), w, hh, boxstyle="round,pad=0,rounding_size=9", fc=fc, ec=ec, lw=2.2, zorder=3))
    c.ax.add_patch(Rectangle((x + 1.2, y + hh - 12), w - 2.4, 12, fc=fc, ec="none", zorder=3))
    c.ax.plot([x, x + w], [y + hh, y + hh], color=ec, lw=1.6, zorder=4)
    if stereo:
        c.ax.text(x + w / 2, y + 15, stereo, fontsize=9.5, style="italic", color=MUTED, ha="center", va="center", zorder=5)
    c.ax.text(x + w / 2, y + hh - 17, name, fontsize=12.5, fontweight="bold", color=INK, ha="center", va="center", zorder=5)
    cy = y + hh + 7
    for f in fields:
        c.ax.text(x + 12, cy + LH / 2, f.replace("$", r"\$"), fontsize=9.6, color=INK, va="center", zorder=5, **MONO)
        cy += LH
    if fields and methods:
        c.ax.plot([x, x + w], [y + hh + fh, y + hh + fh], color=ec, lw=1.0, zorder=4)
    cy = y + hh + fh + 7
    for m in methods:
        c.ax.text(x + 12, cy + LH / 2, m, fontsize=9.6, color=INK, va="center", zorder=5, **MONO)
        cy += LH
    store[key] = (x, y, w, h)
    return y + h


def build(out: str):
    c = Canvas(2000, 1560, "5. Class diagram: who owns what",
               "Boxes = classes (top: fields, bottom: methods). Dashed arrow = implements, solid = uses / creates / owns.")
    B: dict = {}
    X = [40, 560, 1090, 1580]
    W = [440, 450, 450, 380]
    for x, t in zip(X, ["ASR LAYER  (asr_base, asr_gemini, asr_whisper)", "SERVER + AUDIO  (server, endpointer, vad)",
                        "SESSION + LLM  (session, processor, llm)", "DOCUMENT + DATA  (document, ops, usage)"]):
        c.label(x, 128, t, 11.5, "#6B7280", ha="left", bold=True, bg=None)
    G = 42

    # column 1: ASR
    y = 150
    y = cls(c, B, "adapter", X[0], y, W[0], "ASRAdapter", "<<protocol>>  asr_base.py", [],
            ["connect() / close()", "send_audio(pcm)", "activity_start()", "activity_end()", "events() -> AsrEvent"], "neutral") + G
    y = cls(c, B, "gemini", X[0], y, W[0], "GeminiLiveASR", "asr_gemini.py",
            ["transport_factory", "tracker: UsageTracker", "grace_s = 0.15", "finalize_timeout_s = 3.0", "session_max_s = 540"],
            ["_read()  _finalize()", "_recover()  _replay()", "clean_transcript()", "reconcile(interim, final)"], "llm") + G
    y = cls(c, B, "transport", X[0], y, W[0], "LiveTransport", "<<protocol>>",
            [], ["send_audio / activity_start / end", "events(): interim | final_part |", "          done | usage"], "neutral") + G
    y = cls(c, B, "genai", X[0], y, W[0], "GenaiLiveTransport", "google-genai session",
            [], ["open(api_key, model)", "map_message(msg)  # ignores", "           # model-generated text"], "llm") + G
    y = cls(c, B, "whisper", X[0], y, W[0], "WhisperRemoteASR", "optional, implements ASRAdapter",
            ["url = ws://127.0.0.1:8765"], ["WebSocket client to asr_service/", "(faster-whisper, own process)"], "neutral") + G
    cls(c, B, "event", X[0], y, W[0], "AsrEvent", "frozen dataclass", ["kind: partial | final | status", "text: str"], [], "neutral")

    # column 2: server + audio
    y = 150
    y = cls(c, B, "server", X[1], y, W[1], "ws_endpoint", "server.py  create_app()",
            ["asr_factory", "processor_factory", "vad_factory", "tracker: UsageTracker"],
            ["on_audio(frame)", "on_control(msg)", "pump_events()", "GET /usage"], "neutral") + G
    y = cls(c, B, "endpointer", X[1], y, W[1], "Endpointer", "endpointer.py",
            ["short_ms = 300", "long_ms = 1000", "min_speech_ms = 250"],
            ["feed(is_speech, frame_ms)", "  -> start | end | drop", "update_partial(text)", "reset()"], "cmd") + G
    y = cls(c, B, "vad", X[1], y, W[1], "VAD", "<<protocol>>  vad.py", [], ["is_speech(frame) -> bool"], "neutral") + G
    cls(c, B, "energy", X[1], y, W[1], "EnergyVAD", "implements VAD",
        ["min_rms = 400", "ratio = 3.0  (x noise floor)"], ["is_speech(frame) -> bool"], "neutral")

    # column 3: session + llm
    y = 150
    y = cls(c, B, "session", X[2], y, W[2], "Session", "session.py  (one per connection)",
            ["doc: Document", "processor: ContentProcessor", "command_mode", "_queue / _worker", "_unapplied_edits"],
            ["on_partial(text)", "on_final(text)", "undo()  drain()  close()", "_apply_item(item)", "_apply_op(op, raw, mode)",
             "_send_doc(highlight)"], "cmd") + G
    y = cls(c, B, "processor", X[2], y, W[2], "ContentProcessor", "processor.py", ["router: LLMRouter"],
            ["process(buffer, utterance,", "        mode, force_content)", "  -> ProcessResult", "_fallback(...)"], "content") + G
    y = cls(c, B, "router", X[2], y, W[2], "LLMRouter", "llm.py", ["client: LLMClient", "timeout_s = 2.5"],
            ["route(buffer, utterance, locked,", "      mode) -> list[Op]", "raises LLMError"], "llm") + G
    y = cls(c, B, "gclient", X[2], y, W[2], "GeminiClient", "implements LLMClient", ["model = gemini-3.5-flash-lite", "tracker: UsageTracker"],
            ["generate_json(system, prompt,", "     schema, timeout_s) -> str"], "llm") + G
    cls(c, B, "result", X[2], y, W[2], "ProcessResult", "dataclass", ["ops: list[Op]", "used_llm  fallback", "notice: str | None"], [], "neutral")

    # column 4: document + data
    y = 150
    y = cls(c, B, "doc", X[3], y, W[3], "Document", "document.py  (server-owned)",
            ["segments: list[Segment]", "undo_stack: list[UndoEntry]"],
            ["displayed_text()", "add_pending / settle / remove", "apply(op, span) -> ApplyResult", "undo()", "_replace_span(...)"], "data") + G
    y = cls(c, B, "segment", X[3], y, W[3], "Segment", None,
            ["id", "raw", "text | None", "status: pending | clean |", "        raw_fallback", "locked: [(start, end)]"], [], "data") + G
    y = cls(c, B, "undo", X[3], y, W[3], "UndoEntry", None, ["before: list[Segment]", "label", "seg_id"], [], "data") + G
    y = cls(c, B, "ops", X[3], y, W[3], "Op", "ops.py  pydantic union on 'op'", [
        "InsertContent(text, locked)", "InsertFormat('\\n' | '\\n\\n')", "DeleteLastWord / Line / Sentence",
        "Replace(anchor, replacement)", "RemoveLastUtterance", "Undo"], [], "cmd") + G
    bottom = cls(c, B, "usage", X[3], y, W[3], "UsageTracker", "usage.py", ["prices per model", "usage.jsonl"],
                 ["record(model, in, out, ...)", "totals() -> priced"], "data")

    def side(k, s, f=0.5):
        x, y0, w, h = B[k]
        return {"l": (x, y0 + h * f), "r": (x + w, y0 + h * f), "t": (x + w * f, y0), "b": (x + w * f, y0 + h)}[s]

    A = "#4B5563"
    # inside columns
    c.arrow([side("gemini", "t", 0.3), side("adapter", "b", 0.3)], "implements", A, dashed=True, label_dx=48, label_dy=0, fs=10)
    c.arrow([side("gemini", "b", 0.3), side("transport", "t", 0.3)], "uses", A, label_dx=24, label_dy=0, fs=10)
    c.arrow([side("genai", "t", 0.7), side("transport", "b", 0.7)], "implements", A, dashed=True, label_dx=48, label_dy=0, fs=10)
    c.arrow([side("server", "b", 0.5), side("endpointer", "t", 0.5)], "feeds frames to", A, label_dx=62, label_dy=0, fs=10)
    c.arrow([side("energy", "t", 0.5), side("vad", "b", 0.5)], "implements", A, dashed=True, label_dx=48, label_dy=0, fs=10)
    c.arrow([side("session", "b", 0.5), side("processor", "t", 0.5)], "asks for content", A, label_dx=70, label_dy=0, fs=10)
    c.arrow([side("processor", "b", 0.5), side("router", "t", 0.5)], "calls", A, label_dx=24, label_dy=0, fs=10)
    c.arrow([side("router", "b", 0.5), side("gclient", "t", 0.5)], "calls", A, label_dx=24, label_dy=0, fs=10)
    c.arrow([side("doc", "b", 0.5), side("segment", "t", 0.5)], "contains 0..*", A, label_dx=54, label_dy=0, fs=10)
    # across columns
    xs, ys = side("server", "l", 0.12), side("adapter", "r", 0.34)
    c.arrow([(B["server"][0], 215), (B["adapter"][0] + W[0], 215)], "uses", A, label_dy=-14, fs=10)
    c.arrow([(B["server"][0] + W[1], 215), (B["session"][0], 215)], "creates a Session", A, label_dy=-14, fs=10)
    c.arrow([(B["session"][0] + W[2], 215), (B["doc"][0], 215)], "owns", A, label_dy=-14, fs=10)
    r = side("router", "r", 0.5)
    c.arrow([r, (1545, r[1]), (1545, side("ops", "l", 0.4)[1]), side("ops", "l", 0.4)], "returns", "#D9822B", label_dx=-4, label_dy=-14, fs=10, label_at=0)
    g = side("gclient", "r", 0.6)
    c.arrow([g, (1562, g[1]), (1562, side("usage", "l", 0.4)[1]), side("usage", "l", 0.4)], "logs cost", "#B8860B", label_dx=2, label_dy=-14, fs=10, label_at=0)

    stripy = bottom + 28
    for k in B:
        stripy = max(stripy, B[k][1] + B[k][3] + 28)
    c.box(40, stripy, 1920, 108,
          "Pure function modules (no state, easy to unit-test)\n"
          "grammar.match_command   punctuation.punctuation_pass   fastpath.is_fast_path / sentence_case   grounder.find_anchor / is_noop\n"
          "checks.check_insert   text_ops.delete_last_word / line / sentence   normalize.strip_fillers / normalize_numbers / match_case",
          "white", 12, lw=1.6, mono_after=1)
    print("content bottom:", stripy + 108, "of canvas 1560")
    c.save(out)
