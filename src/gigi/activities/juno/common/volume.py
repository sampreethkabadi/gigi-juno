"""Louder speech for Juno, done in software.

The robot's speaker is inside the HDMI screen. HDMI audio on the Orange Pi has
no volume control in Linux (no ALSA mixer), so the only knob software has is
the sound data itself. Gigi's speech peaks around half of full scale, so there
is room to make it about 2x louder without any distortion, and more with a
gentle limiter that rounds off only the loudest peaks.

Nothing here changes the cached speech files on disk: each sound is boosted in
memory right before it plays, and rebuilt if the volume setting changes.
"""

from __future__ import annotations

from typing import Any

import numpy as np

MIN_PCT, MAX_PCT = 50, 300
KNEE = 0.8  # samples above this are rounded off smoothly instead of clipping


def clamp_pct(pct: Any, default: int = 200) -> int:
    try:
        return int(min(MAX_PCT, max(MIN_PCT, round(float(pct)))))
    except (TypeError, ValueError):
        return default


def soft_limit(x: np.ndarray, knee: float = KNEE) -> np.ndarray:
    """Leave quiet samples alone; squeeze anything above `knee` so it never passes 1.0."""
    x = np.asarray(x, dtype=np.float32)
    a = np.abs(x)
    over = a > knee
    if not over.any():
        return x
    out = x.copy()
    room = 1.0 - knee
    out[over] = np.sign(x[over]) * (knee + room * np.tanh((a[over] - knee) / room))
    return out


def boost(x: np.ndarray, pct: int) -> np.ndarray:
    """Scale float audio (range -1..1) by pct/100, then soft-limit."""
    g = pct / 100.0
    y = np.asarray(x, dtype=np.float32) * g
    return soft_limit(y) if g > 1.0 else y


def install(speech: Any, get_pct) -> bool:
    """Wrap speech.play_audio so every sound plays at the current volume.

    get_pct() is read on every play, so a change from the console applies to
    the very next sentence. Returns False if this Gigi version can't be wrapped
    (speech then plays exactly as before).
    """
    original = getattr(speech, "play_audio", None)
    if speech is None or not callable(original) or getattr(speech, "_juno_volume", False):
        return False

    def play_audio(file, *args, **kwargs):
        try:
            _prepare(speech, file, clamp_pct(get_pct()))
        except Exception as e:  # never lose speech because of the boost
            print(f"[Juno] Volume boost skipped ({e})", flush=True)
        return original(file, *args, **kwargs)

    speech.play_audio = play_audio
    speech._juno_volume = True
    return True


def _prepare(speech: Any, file: str, pct: int) -> None:
    entry = speech.audio_objects.get(file)
    if not isinstance(entry, dict) or entry.get("_juno_pct") == pct:
        return
    if "data" in entry:  # sounddevice backend: float array in memory
        orig = entry.setdefault("_juno_orig", entry["data"])
        entry["data"] = boost(orig, pct)
    elif "sound" in entry:  # pygame backend (the robot's default)
        import pygame
        from pygame import mixer
        import soundfile as sf

        init = mixer.get_init()
        if not init:
            return
        freq, size, channels = init
        if abs(size) != 16:
            return
        y, sr = sf.read(file, dtype="float32", always_2d=True)
        if sr != freq:
            return  # rate mismatch would change pitch; play the original
        if y.shape[1] < channels:
            y = np.repeat(y[:, :1], channels, axis=1)
        y = boost(y[:, :channels], pct)
        pcm = np.ascontiguousarray((y * 32767).astype(np.int16))
        entry["sound"] = pygame.sndarray.make_sound(pcm)
    entry["_juno_pct"] = pct
