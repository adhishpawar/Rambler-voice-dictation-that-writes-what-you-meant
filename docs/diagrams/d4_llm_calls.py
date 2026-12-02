from lib import Canvas


def build(out: str):
    c = Canvas(1900, 1430, "4. Gemini calls: when they happen, what they see, what guards the answer",
               "Two Gemini models are involved. Canonical commands (grammar matches) never reach the cleanup model.")

    # ---- row 1: is the cleanup LLM called? ---------------------------------------------
    c.label(40, 128, "Is the cleanup LLM called for this utterance?  (checked in this order, first match wins)", 12.5, "#1F2937", ha="left", bold=True, bg=None)
    xs = [40, 415, 790, 1165, 1540]
    c.box(xs[0], 150, 320, 125, "ASR final text\nGemini Live transcript\nof one utterance", "ui", 12)
    c.box(xs[1], 150, 320, 125, "Only fillers?\n'um uh hmm'\nignored", "neutral", 12)
    c.box(xs[2], 150, 320, 125, "Grammar command?\n'delete last word'\n'change X to Y'", "cmd", 12)
    c.box(xs[3], 150, 320, 125, "Fast path?\nclean text, no fillers,\nrepairs, cue words", "content", 12)
    c.box(xs[4], 150, 320, 125, "Everything else\nCALL the cleanup\nLLM (one call)", "llm", 12.5, lw=3)
    for i in range(4):
        c.arrow([(xs[i] + 320, 212), (xs[i + 1], 212)])
    for i in (1, 2, 3):
        c.pill(xs[i] + 105, 290, "NO LLM CALL", "neutral", 10.5)

    # ---- row 2: the two Gemini calls ---------------------------------------------------
    c.box(40, 350, 900, 395,
          "CALL 1   Speech to text: Gemini Live   (gemini-3.5-transcribe-live)\n"
          "when      the audio of every utterance, from activity_start to activity_end\n"
          "sees      raw audio only: 16 kHz PCM16, sent in 100 ms chunks\n"
          "returns   interim text (cumulative) + one final transcript; it never replies\n"
          "mode      VERBATIM, TEXT output, manual voice detection (our endpointer decides)\n"
          "billing   audio in $3.50 / 1M tokens (25 tokens per second)\n"
          "          text out $21 / 1M tokens (175 per minute)   =   about $0.009 per minute\n"
          "failure   reconnect and replay the audio, 3 tries, then status 'error'\n"
          "limits    ~10 minutes per connection; renewed after 9 minutes between utterances",
          "llm", 12, align="left", pad=26, mono_after=1)
    c.box(980, 350, 880, 395,
          "CALL 2   Cleanup and routing   (gemini-3.5-flash-lite)\n"
          "when      only the 'everything else' branch above\n"
          "sees      <buffer> the document so far </buffer>\n"
          "          <utterance> your words, spoken symbols wrapped as [,] </utterance>\n"
          "          <mode> auto | command </mode>   + a system prompt of 8 rules\n"
          "returns   JSON {ops: [insert_content, delete_last_word, delete_last_line,\n"
          "          delete_last_sentence, replace(anchor, replacement),\n"
          "          remove_last_utterance, undo]}  in execution order\n"
          "settings  temperature 0, JSON schema, timeout 2.5 s\n"
          "billing   $0.30 / 1M input, $2.50 / 1M output;  measured average about\n"
          "          406 tokens in and 34 out = $0.0002 per call",
          "llm", 12, align="left", pad=26, mono_after=1)
    c.arrow([(1700, 275), (1700, 350)], None, "#D9822B", lw=2.6)

    # ---- row 3: guards -----------------------------------------------------------------
    c.label(330, 764, "Guards run on every cleanup answer, in this order (processor.py, checks.py)", 12.5, "#1F2937", ha="left", bold=True, bg=None)
    gx = [40 + i * 308 for i in range(6)]
    gtxt = [
        "1  Parse\ninvalid JSON, unknown op,\ntimeout or API error\nraise LLMError",
        "2  Normalise\nstrip leading spaces;\ncap line breaks at what\nyou actually said",
        "3  check_insert\nno new numbers, URLs or\nmid-sentence names;\n60% of words are yours",
        "4  Locked symbols\nevery spoken comma and\nnew line survives, in order,\nacross all inserts",
        "5  Spurious edit\nan edit op beside an insert\nthat holds 90% of your words\nis dropped",
        "6  force_content\nre-run of an ungrounded\n'change ...': edits ignored,\nthe words always inserted",
    ]
    for i, (x, t) in enumerate(zip(gx, gtxt)):
        c.box(x, 822, 285, 150, t, "guard", 11.5)
        if i < 5:
            c.arrow([(x + 285, 897), (x + 308, 897)])
    c.arrow([(1700, 745), (1700, 790), (182, 790)], None, "#D9822B", lw=2.4, head=False)
    c.arrow([(182, 790), (182, 822)], None, "#D9822B", lw=2.4)

    # ---- row 4: outcomes ---------------------------------------------------------------
    c.arrow([(900, 972), (900, 1010)], "any failure", "#C0392B", label_dx=50, label_dy=0)
    c.arrow([(1700, 972), (1700, 1010)], "all pass", "#2E8B57", label_dx=42, label_dy=0)
    c.box(40, 1010, 1260, 150,
          "FALLBACK   (never lose what you said)\n"
          "strip fillers in code, apply sentence casing, flag the segment raw_fallback, keep locked symbols\n"
          "command mode: nothing is inserted, notice \"didn't understand that command\"\n"
          "every failure is logged with the input and the output", "guard", 12, pad=18)
    c.box(1330, 1010, 530, 150,
          "ACCEPT\nsettle the pending segment with the\ncleaned text, then run any embedded\nedit ops in order", "content", 12)

    # ---- row 5: tracking ---------------------------------------------------------------
    c.box(40, 1200, 1260, 130,
          "Cost tracking\nevery Gemini call is appended to usage.jsonl: model, tokens, estimated USD, latency\n"
          "GET /usage and scripts/usage_report.py price it per model;  so far about $0.10 for 404 calls\n"
          "speech cost is an estimate, Gemini returns no usage numbers for transcription", "data", 12, pad=16)
    c.box(1330, 1200, 530, 130,
          "Quality check\n115 golden cases, real Gemini:\n100% pass, command precision 100%,\nfaithfulness failures 0%", "white", 12, lw=1.6)
    c.box(40, 1350, 1820, 56,
          "Grammar commands, filler-only utterances and fast-path text make no cleanup call, so most voice commands cost only the speech-to-text.",
          "white", 12.5, bold_first=False, lw=1.4)
    c.save(out)
