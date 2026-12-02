from lib import Canvas


def build(out: str):
    c = Canvas(1900, 1230, "1. Main pipeline: microphone to document",
               "Every utterance takes this path. The server owns the document; the browser only renders snapshots.")

    # ---- lane 1: capture and endpointing -------------------------------------------------
    c.lane(30, 125, 1840, 285, "A  CAPTURE AND ENDPOINTING   (browser to server, per 30 ms frame)", "ui")
    c.box(60, 185, 310, 190, "Browser microphone\nAudioWorklet resamples to\n16 kHz mono PCM16\nposts 30 ms frames\n(960 bytes each)", "ui", 12.5)
    c.box(480, 185, 360, 190, "server.py  on_audio()\nignored until you press Dictate\nframe_ms = len(frame) / 32\nkeeps the last 300 ms as\npre-roll so the first syllable\nis never clipped", "neutral", 12)
    c.box(950, 185, 320, 190, "EnergyVAD (vad.py)\nRMS volume of the frame\nis_speech = RMS above\nmax(400, 3 x noise floor)\nreturns True / False", "neutral", 12)
    c.box(1380, 185, 460, 190, "Endpointer (endpointer.py)\nstart: first speech frame\nend: silence >= 300 ms if the live partial\nis already a canonical command,\notherwise silence >= 1000 ms\ndrop: under 250 ms of speech = noise", "cmd", 12)
    c.arrow([(370, 280), (480, 280)], "WebSocket\nbinary", "#6D4AC2", label_dy=-28)
    c.arrow([(840, 280), (950, 280)], color="#4B5563")
    c.arrow([(1270, 280), (1380, 280)], color="#4B5563")

    # ---- lane 2: transcription ---------------------------------------------------------
    c.lane(30, 450, 1840, 305, "B  TRANSCRIPTION   (server to Gemini Live)", "llm")
    c.box(1400, 510, 440, 205, "Gemini Live  (Google cloud)\ngemini-3.5-transcribe-live\nmanual voice detection\nVERBATIM mode, TEXT output only\nnever generates a reply\n~ $0.009 per minute of audio", "llm", 12)
    c.box(930, 510, 400, 205, "GeminiLiveASR (asr_gemini.py)\nactivity_start, then audio in\n100 ms chunks, then activity_end\nkeeps the utterance audio\nreconnects and replays (3 tries)\nrenews the session every 9 min", "llm", 11.5)
    c.box(470, 510, 400, 205, "Transcript clean-up\nclean_transcript:\n{comma} becomes the word comma\nreconcile: if the final lost\n'new line' or 'colon', use the\nlast interim text instead", "guard", 11.5)
    c.box(60, 510, 350, 205, "What comes out\npartial = cumulative live text\n(grey text in the UI, and it\nfeeds the endpointer)\nfinal = ONE transcript per\nutterance, 300-600 ms after end", "neutral", 11.5)
    c.arrow([(1610, 375), (1610, 440), (1180, 440), (1180, 510)], "activity_start / audio / activity_end", "#4B5563", label_at=1)
    c.arrow([(1330, 612), (1400, 612)], "audio", "#D9822B", both=True, label_dy=-24)
    c.arrow([(930, 612), (870, 612)], color="#4B5563")
    c.arrow([(470, 612), (410, 612)], color="#4B5563")

    # ---- lane 3: decide, apply, render ---------------------------------------------
    c.lane(30, 795, 1840, 285, "C  DECIDE, APPLY, RENDER   (server owns the document)", "cmd", right=True)
    c.box(60, 855, 330, 190, "Session.on_final(text)\nfillers only? ignore it\nmatch_command(text)\nmatched: command path\nnot matched: content path\n(details in diagram 2)", "cmd", 12)
    c.box(480, 855, 340, 190, "One ordered worker\nstrict speech order\na command waits until earlier\ncleanups are settled, so it\nacts on the cleaned text", "cmd", 12)
    c.box(910, 855, 340, 190, "Document\nSegment list + undo snapshots\ndisplayed_text() = what every\ncommand operates on\npending segments show raw text", "data", 12)
    c.box(1340, 855, 500, 190, "Browser renders the doc message\n{type: doc, text, highlight, undo_label}\nblack text = document, grey = live partial\nchanged span fades a yellow highlight\ncleaned text swaps in with a soft fade\nUndo tooltip = last action", "ui", 12)
    c.arrow([(235, 715), (235, 855)], "final text", "#4B5563", label_dx=42, label_dy=0)
    c.arrow([(390, 950), (480, 950)])
    c.arrow([(820, 950), (910, 950)], "apply", "#4B5563", label_dy=-24)
    c.arrow([(1250, 950), (1340, 950)], "snapshot", "#6D4AC2", label_dy=-24)

    # ---- timing strip --------------------------------------------------------------
    c.box(30, 1105, 1840, 100,
          "Measured with real Gemini on synthetic speech\nspeech ends, +300 ms endpoint silence, +300-600 ms final transcript:  a command lands about 0.6-0.9 s after you stop talking.\n"
          "Content: raw text appears about 0.5 s after you stop, the cleaned text about 1.3 s.", "white", 12.5, bold_first=True, lw=1.4)
    c.save(out)
