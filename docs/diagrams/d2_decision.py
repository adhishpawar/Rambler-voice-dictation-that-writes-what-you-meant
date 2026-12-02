from lib import Canvas


def build(out: str):
    c = Canvas(1900, 1500, "2. Command or content? How every utterance is decided",
               "Two deterministic gates first (fillers, grammar), then the content path. No button is involved.")

    c.box(650, 116, 600, 68, "ASR final text\none utterance, e.g. 'Um, delete the last word.'", "ui", 12.5)
    c.arrow([(950, 184), (950, 197)])
    c.diamond(950, 252, 400, 110, "Only fillers?\n(um, uh, er, hmm)", "white", 12.5)
    c.arrow([(1150, 252), (1250, 252)], "yes", "#4B5563", label_dy=-16)
    c.box(1250, 217, 480, 70, "ignored: nothing inserted,\nno empty segment is created", "neutral", 12, bold_first=False)
    c.arrow([(950, 307), (950, 352)], "no", "#4B5563", label_dx=16, label_dy=0)

    c.box(400, 352, 1100, 156, "Grammar gate  match_command(text)   (grammar.py, no LLM)\n"
          "1  normalize: lowercase, drop um/uh, strip trailing . , ! ?\n"
          "2  known mishearings: 'delete lost word' becomes 'delete last word'\n"
          "3  anchored regex: the WHOLE utterance must match, so 'tell Priya to change the date' fails\n"
          "4  chain guard: 'change X to Y and delete last word' is NOT a single command", "cmd", 12, align="left", pad=22)
    c.arrow([(950, 508), (950, 536)])
    c.diamond(950, 590, 340, 104, "Matches a\ncommand?", "white", 13)

    # branches
    c.arrow([(780, 590), (480, 590), (480, 688)], "yes", "#2F6BC9", label_at=0, label_dy=-16)
    c.arrow([(1120, 590), (1420, 590), (1420, 688)], "no", "#2E8B57", label_at=0, label_dy=-16)

    # ---- command lane ---------------------------------------------------------------
    c.lane(30, 678, 910, 730, "COMMAND PATH   (deterministic, about 0 ms, no LLM)", "cmd")
    c.box(55, 722, 860, 292,
          "Canonical commands (all accept 'please')\n"
          "delete (the) last word                 DeleteLastWord\n"
          "delete (the) last|previous line        DeleteLastLine\n"
          "delete (the) last|previous sentence    DeleteLastSentence\n"
          "scratch that                           RemoveLastUtterance\n"
          "undo   |   undo that                   Undo\n"
          "new line   |   new paragraph           InsertFormat\n"
          "change X to Y   |   replace X with Y   Replace(anchor, replacement)",
          "cmd", 12, align="left", pad=26, mono_after=1)
    c.arrow([(485, 1014), (485, 1056)])
    c.box(55, 1056, 860, 178,
          "Replace gets extra checks (Session._apply_op)\n"
          "X and Y equal after normalising  >  notice 'couldn't tell what to change'\n"
          "find_anchor on the current text: exact, number forms, fuzzy, phonetic;\n"
          "last occurrence; whole words only\n"
          "found  >  apply and highlight the new text\n"
          "not found  >  NOT a command: the words are inserted as text", "guard", 11.5, align="left", pad=22)
    c.arrow([(485, 1234), (485, 1268)])
    c.box(55, 1268, 860, 112,
          "Ordered worker  >  Document.apply   (diagram 3)\n"
          "empty document  >  notice 'nothing to edit'    every change pushes an undo snapshot", "data", 11.5, pad=14)

    # ---- content lane ---------------------------------------------------------------
    c.lane(960, 678, 910, 730, "CONTENT PATH   (everything else)", "content")
    c.box(985, 722, 860, 118,
          "punctuation_pass   (punctuation.py)\n"
          "spoken 'comma' becomes ,   'new line' becomes a line break   'new paragraph' a blank line\n"
          "the symbols are LOCKED: no later step may remove or move them\n"
          "'colon', 'full stop', 'period' are ambiguous words, so they are left for the LLM", "content", 11.5, pad=14)
    c.arrow([(1415, 840), (1415, 870)])
    c.box(985, 870, 860, 152,
          "Fast path test   (fastpath.py), ALL must hold\n"
          "no filler words (um, uh, er, hmm)\n"
          "no repair words (no wait, i mean, actually, sorry, scratch, rather)\n"
          "no ambiguous punctuation words (colon, period, full stop)\n"
          "no command cue words (delete, change, replace, remove, undo)", "white", 11.5, align="left", pad=22)
    c.arrow([(1200, 1022), (1200, 1074)], "yes", "#2E8B57", label_dx=18, label_dy=0)
    c.arrow([(1640, 1022), (1640, 1074)], "no", "#D9822B", label_dx=18, label_dy=0)
    c.box(985, 1074, 400, 176,
          "FAST PATH\nsentence_case(text):\ncapital letters, final full stop\nno LLM, instant\nRunning late, be there by 7.", "content", 11.5)
    c.box(1415, 1074, 430, 176,
          "ONE Gemini cleanup call  (diagram 4)\nfillers are stripped in code first\n'um so I think we should...'\n'saturday no wait sunday'\n'see you at seven delete last\nword eight'", "llm", 11.5)
    c.arrow([(1185, 1250), (1185, 1282)], None)
    c.arrow([(1630, 1250), (1630, 1282)], None)
    c.box(985, 1282, 860, 100,
          "Worker applies the result in order\n"
          "settle the pending segment with the cleaned text, then run any embedded edit ops\n"
          "any guard failure = fallback text (fillers removed, sentence case, flagged raw_fallback)", "data", 11.5, pad=14)

    c.box(30, 1420, 1840, 56,
          "Same worker, same Document, same doc message for both paths.   Order is always the order you spoke.",
          "white", 12.5, bold_first=False, lw=1.4)
    c.save(out)
