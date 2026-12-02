import numpy as np

from rambler.endpointer import Endpointer
from rambler.vad import EnergyVAD


def run(ep, pattern, frame=30):
    """pattern: list of (is_speech, ms); feeds one call per frame."""
    events = []
    for is_speech, ms in pattern:
        for _ in range(ms // frame):
            e = ep.feed(is_speech, frame)
            if e:
                events.append(e)
    return events


def test_long_silence_for_content():
    ep = Endpointer(300, 1000, 250)
    assert run(ep, [(True, 900), (False, 600)]) == ["start"]
    assert run(ep, [(False, 450)]) == ["end"]


def test_short_silence_when_partial_is_command():
    ep = Endpointer(300, 1000, 250)
    run(ep, [(True, 600)])
    ep.update_partial("delete last word")
    assert run(ep, [(False, 330)]) == ["end"]


def test_non_command_partial_keeps_long_threshold():
    ep = Endpointer(300, 1000, 250)
    run(ep, [(True, 600)])
    ep.update_partial("see you at seven")
    assert run(ep, [(False, 600)]) == []


def test_short_burst_dropped():
    ep = Endpointer(300, 1000, 250)
    assert run(ep, [(True, 120), (False, 1100)]) == ["start", "drop"]


def test_pause_inside_utterance_does_not_end_it():
    ep = Endpointer(300, 1000, 250)
    assert run(ep, [(True, 600), (False, 600), (True, 600), (False, 1100)]) == ["start", "end"]


def test_new_utterance_resets_command_flag():
    ep = Endpointer(300, 1000, 250)
    run(ep, [(True, 600)]); ep.update_partial("undo")
    assert run(ep, [(False, 330)]) == ["end"]
    run(ep, [(True, 600)])
    assert run(ep, [(False, 330)]) == []


def test_energy_vad():
    vad = EnergyVAD()
    assert vad.is_speech(b"\x00\x00" * 480) is False
    tone = (np.sin(np.arange(480) / 5) * 8000).astype(np.int16).tobytes()
    assert vad.is_speech(tone) is True
