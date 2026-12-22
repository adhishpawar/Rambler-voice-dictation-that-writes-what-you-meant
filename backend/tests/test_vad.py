"""Issue #1: the VAD must not lock on under steady noise, and must hear soft voices."""
import numpy as np
import pytest

from rambler.endpointer import Endpointer
from rambler.vad import EnergyVAD

N = 480                                            # one 30 ms frame at 16 kHz


def audio(noise_rms, voice_rms=0, sentences=0, length_s=6, total_s=60, seed=7):
    """Gaussian background with `sentences` evenly spaced bursts of Gaussian "voice"."""
    rng = np.random.default_rng(seed)
    x = rng.normal(0, noise_rms, total_s * 16000)
    for i in range(sentences):
        a = int((i * total_s / sentences + 2) * 16000)
        v = rng.normal(0, voice_rms, length_s * 16000)
        x[a:a + v.size] += v
    return x


def run(x):
    """-> (utterances ended, longest utterance in seconds, still speaking at the end)"""
    vad, ep = EnergyVAD(), Endpointer(300, 1000, 250)
    pcm = np.clip(x, -32768, 32767).astype(np.int16)
    ends, longest, started = 0, 0.0, None
    for i in range(0, pcm.size - N + 1, N):
        ev = ep.feed(vad.is_speech(pcm[i:i + N].tobytes()), 30)
        if ev == "start":
            started = i
        elif ev in ("end", "drop"):
            ends += ev == "end"
            longest, started = max(longest, (i - started) / 16000), None
    if started is not None:
        longest = max(longest, (pcm.size - started) / 16000)
    return ends, longest, ep.speaking


def test_steady_loud_noise_alone_starts_nothing():
    assert run(audio(600)) == (0, 0.0, False)


def test_sentences_over_steady_loud_noise_stay_separate():
    ends, longest, speaking = run(audio(600, voice_rms=3000, sentences=5))
    assert (ends, speaking) == (5, False) and longest < 9


def test_noise_switching_on_in_a_quiet_room_ends_by_itself():
    x = audio(40)
    x[3 * 16000:] = np.random.default_rng(1).normal(0, 600, x.size - 3 * 16000)
    ends, longest, speaking = run(x)
    assert ends <= 1 and longest < 10 and not speaking


def test_soft_voice_in_a_quiet_room_is_heard():
    assert run(audio(40, voice_rms=300, sentences=5))[0] == 5


def test_quiet_room_behaviour_is_unchanged():
    assert run(audio(40, voice_rms=3000, sentences=5))[::2] == (5, False)
    assert run(audio(40, voice_rms=3000, sentences=15, length_s=2, total_s=80))[0] == 15
    assert run(audio(40)) == (0, 0.0, False)
    assert run(audio(250)) == (0, 0.0, False)


def test_an_utterance_is_closed_at_the_maximum_length():
    ep = Endpointer(300, 1000, 250, max_utterance_ms=3000)
    events = [e for e in (ep.feed(True, 30) for _ in range(150)) if e]
    assert events == ["start", "end", "start"]                  # cut at 3 s, speech carries on


@pytest.mark.parametrize("noise_rms, voice_rms", [(40, 3000), (250, 3000), (600, 3000), (40, 300)])
def test_the_whole_sentence_is_heard_not_just_its_start(noise_rms, voice_rms):
    x = np.clip(audio(noise_rms, voice_rms, sentences=5), -32768, 32767).astype(np.int16)
    vad = EnergyVAD()
    heard = [vad.is_speech(x[i:i + N].tobytes()) for i in range(0, x.size - N + 1, N)]
    for s in range(5):
        first = (s * 12 + 2) * 16000 // N                       # each sentence lasts 6 s = 200 frames
        assert sum(heard[first + 1:first + 199]) >= 0.98 * 198
