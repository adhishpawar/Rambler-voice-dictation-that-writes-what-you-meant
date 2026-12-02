from lib import Canvas


def build(out: str):
    c = Canvas(1900, 1480, "3. Voice command flow: from words to an edited document",
               "Worked example: the document says  'We start at eight, so be there by eight, not eighteen.'  and you say  'Change eight to nine.'")

    # ---- row 1: to the worker ------------------------------------------------------
    c.box(40, 125, 400, 140, "1  ASR final\n'Change eight to nine.'\n(Gemini Live transcript)", "ui", 12.5)
    c.box(520, 125, 470, 140, "2  Grammar gate (grammar.py)\nnormalize > 'change eight to nine'\nfullmatch >\nReplace(anchor=eight, replacement=nine)", "cmd", 12)
    c.box(1070, 125, 360, 140, "3  Session queue\nitem holds the ops\n_unapplied_edits += 1\n(blocks 'pending' display)", "cmd", 12)
    c.box(1510, 125, 350, 140, "4  Ordered worker\nwaits until all earlier\nitems are applied", "cmd", 12)
    for a, b in ((440, 520), (990, 1070), (1430, 1510)):
        c.arrow([(a, 195), (b, 195)])

    # ---- row 2: which op? ----------------------------------------------------------
    c.arrow([(1685, 265), (1685, 312), (250, 312)], None, "#4B5563", lw=2.2, head=False)
    c.label(950, 312, "Session._apply_op(op): one branch per op type", 11.5, "#4B5563")
    for x in (250, 880, 1480):
        c.arrow([(x, 312), (x, 350)])

    c.box(40, 350, 420, 232,
          "Replace(X, Y)\n1  X equal to Y after normalising?\n    notice: couldn't tell what to change\n2  find_anchor(displayed text, X)\n3  span found: Document.apply(op, span)\n4  not found: inserted as text\n    (command mode: notice instead)", "cmd", 11.5, align="left", pad=18)
    c.box(530, 350, 700, 232,
          "DeleteLastWord / Line / Sentence\n1  displayed = Document.displayed_text()\n2  new text = text_ops function (delete_last_word ...)\n3  diff old and new: common prefix cp, suffix cs\n    removed span = [cp, len(old) - cs)\n4  empty document: notice 'nothing to edit'", "cmd", 11.5, align="left", pad=18)
    c.box(1300, 350, 560, 232,
          "Simple ops\nRemoveLastUtterance: drop the last segment\nInsertFormat: add a segment of \\n or \\n\\n\nUndo: restore the previous snapshot\n    (stack empty: notice 'nothing to undo')\nInsertFormat / Undo never need a span", "cmd", 11.5, align="left", pad=18)

    # ---- row 3: details --------------------------------------------------------------
    c.arrow([(250, 582), (250, 640)], "the span", "#2F6BC9", label_dx=36, label_dy=0)
    c.box(40, 640, 940, 360,
          "find_anchor: score every word window against the anchor   (grounder.py)\n"
          "anchor 'eight' normalizes to '8'; threshold = 85\n"
          "window            position   normalized   score   kept?\n"
          "eight             12-17      8            100     yes\n"
          "eight             34-39      8            100     yes  <  LAST one wins\n"
          "eighteen          45-53      18           67      no   (decoy is rejected)\n"
          "score: exact or number forms equal = 100, fuzzy ratio, phonetic match = 90\n"
          "keep windows >= 85, then those within 3 points of the best, then take the LAST\n"
          "windows are whole words only, so 'cat' can never match inside 'category'\n"
          "result: span (34, 39)", "guard", 12, align="left", pad=22, mono_after=1)
    c.arrow([(980, 800), (1040, 800)])
    c.box(1040, 640, 820, 360,
          "Document._replace_span(start, end, new, label)\n"
          "1  push an undo snapshot first: deep copy of every segment + the label\n"
          "2  find the segments that overlap the span (layout offsets)\n"
          "3  merged = prefix + new text + suffix\n"
          "    new = match_case('eight', 'nine') = 'nine'\n"
          "4  rewrite that segment in place (a cross-segment span merges\n"
          "    them); an empty result removes the segment\n"
          "5  ApplyResult(applied=True, highlight=(34, 38),\n"
          "    label \"Changed 'eight' to 'nine'\")\n"
          "Delete ops go through the same function with an empty replacement.", "data", 12, align="left", pad=22)

    # ---- row 4: results (flow runs right to left) --------------------------------------
    c.arrow([(1570, 1000), (1570, 1050)], "result", "#4B5563", label_dx=36, label_dy=0)
    c.box(1280, 1050, 580, 150, "ApplyResult\napplied, highlight, notice, reason\nevery op type ends here;\nnotice 'nothing to edit' = text unchanged", "neutral", 12)
    c.box(600, 1050, 600, 150, "Session._send_doc\n{type: doc, highlight: {start: 34, end: 38},\n undo_label: Changed 'eight' to 'nine',\n text: We start at eight, so be there\n by nine, not eighteen.}", "cmd", 11.5)
    c.box(40, 1050, 480, 150, "Browser\nrenders the text, fades a yellow\nhighlight over 'nine' for 1.2 s,\nenables Undo with the tooltip", "ui", 12)
    c.arrow([(1280, 1125), (1200, 1125)])
    c.arrow([(600, 1125), (520, 1125)])

    # ---- guarantees --------------------------------------------------------------------
    c.box(40, 1250, 590, 200,
          "Ordering\nOne worker applies items in the order\nyou spoke. A command waits for earlier\ncleanups, so it edits the CLEANED text.\nLater content is shown as pending only\nwhen no command is queued ahead of it.", "white", 11.5, lw=1.6)
    c.box(655, 1250, 590, 200,
          "Undo\nEvery change = one full snapshot, so undo\nis trivially correct. The cleanup swap\n(raw text to cleaned text) is NOT an undo\nstep but patches older snapshots.\nscratch that = remove the last segment.", "white", 11.5, lw=1.6)
    c.box(1270, 1250, 590, 200,
          "When it can't do the edit\nempty document: notice, nothing changes\nanchor missing: words become text\nsame word both sides: notice\nLLM edit ops that don't ground are ignored\nNothing is ever silently dropped.", "guard", 11.5, lw=1.6)
    c.save(out)
