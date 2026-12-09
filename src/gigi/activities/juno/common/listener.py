"""Always-on keyword listening for Juno.

Why: listening in 5-second chunks (the old way) restarts the microphone each
time, so a word spoken at a chunk boundary is lost, and full speech-to-text is
overkill for one-word answers. Vosk with a fixed word list ("grammar") is made
for this: it only has to choose between a handful of words, so short answers
like "done" or "yes" are recognized far more reliably.

The listener runs in a background thread for as long as Juno runs. It ignores
everything while Juno is speaking (so Juno never hears itself) and puts each
recognized phrase on a queue.

If Vosk, its model, or the microphone is missing, ``KeywordListener.start()``
returns False and Juno falls back to Gigi's normal listening.
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from typing import Callable, Optional

# Everything Juno can ask about. Vosk only considers these (plus "[unk]").
GRAMMAR = [
    "done", "all done", "i'm done", "finished", "i did it", "i took it",
    "yes", "yeah", "yep", "okay", "ok",
    "now", "ready", "later", "not now", "wait", "no",
    "pup", "puppy", "dog", "doggy", "cat", "kitty", "kitten", "bear", "teddy",
]

# Words that are a complete answer by themselves: act on them as soon as Vosk's
# running ("partial") guess contains them, instead of waiting for the child to
# stop talking. That removes most of the delay.
INSTANT = {"now", "ready", "later", "wait", "pup", "puppy", "dog", "doggy", "cat", "kitty", "kitten",
           "bear", "teddy"}
# "done", "finished", "yes"... are NOT instant: a false "done" would log a dose
# that wasn't taken. They wait for the end of the phrase (~0.2 s) and must pass
# Vosk's per-word confidence check.
MIN_CONF = 0.7  # every word in the phrase must reach this, or the whole phrase is ignored


INSTANT_STABLE_BLOCKS = 2  # the short answer must stay the same for 0.2 s...
INSTANT_QUIET_BLOCKS = 2   # ...and the speaker must have gone quiet for 0.2 s


def instant_ok(raw_words: list) -> bool:
    """React instantly only to a short answer, not to a list word buried in a
    sentence. In testing, an adult saying "the weather is really nice today"
    was decoded as "wait" and became an instant "later". So the answer must be
    short, stay unchanged, and be followed by a moment of quiet (the sentence
    didn't go on). Longer phrases still count after the phrase ends and passes the
    confidence check.
    """
    return len(raw_words) <= 2 and "[unk]" not in raw_words

def lowpass_taps(step: int, n: int = 63):
    """Windowed-sinc low-pass for downsampling by ``step`` (cutoff just under the new Nyquist)."""
    import numpy as np
    k = np.arange(n) - (n - 1) / 2
    fc = 0.45 / step
    h = 2 * fc * np.sinc(2 * fc * k) * np.hamming(n)
    return (h / h.sum()).astype("float32")


MODEL_DIR_NAMES = ("vosk-model-small-en-us-0.15", "vosk-model-small-en-us", "vosk-model-en-us-0.22-lgraph")
TARGET_RATE = 16000
STREAM_BUFFER_S = 1.0  # seconds of mic audio the sound system holds if we fall behind
MUTE_TAIL_S = 0.8  # keep ignoring audio this long after Juno stops speaking (room echo)

# Live Mic tab on the website. Live events are only sent while the website asks
# for them (it repeats the request as a keepalive), so the Bluetooth link isn't
# busy with mic traffic during a normal demo.
LIVE_KEEPALIVE_S = 45.0
LEVEL_REPORT_S = 0.5              # level bar updates per second: 2 (Bluetooth is slow)
PARTIAL_REPORT_S = 0.3            # "hearing right now" updates at most this often
CLIP_MAX_S = 4.0
CLIP_RATE = 8000                  # recordings are sent at 8 kHz: half the data, speech still clear
CLIP_CHUNK_CHARS = 12000          # base64 characters per event (smaller than a photo)
CLIP_PART_GAP_S = 0.4             # pause between pieces so routine messages get through
# "All words" runs a second, heavier recognizer (about 4x the CPU of the keyword one).
# It turns itself off if the robot starts dropping audio.
ALL_WORDS_MAX_DROPS = 3           # dropped-audio events within ALL_WORDS_WINDOW_S
ALL_WORDS_WINDOW_S = 10.0
GAIN_RANGE = (0.5, 30.0)
CONF_RANGE = (0.4, 0.95)
HIGHPASS_HZ = 100.0               # removes motor hum, fan rumble and DC offset below speech


def clamp(x: float, lo_hi: tuple) -> float:
    return max(lo_hi[0], min(lo_hi[1], x))


def clean_words(text: str) -> str:
    return " ".join((text or "").replace("[unk]", " ").split())


def wav_bytes(pcm: bytes, rate: int = CLIP_RATE) -> bytes:
    """16-bit mono PCM -> a WAV file the browser can play."""
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def highpass_coeffs(rate: int, cutoff: float = HIGHPASS_HZ):
    """One-pole high-pass filter (b, a) for scipy.signal.lfilter."""
    import math
    rc = 1.0 / (2 * math.pi * cutoff)
    a = rc / (rc + 1.0 / rate)
    return [a, -a], [1.0, -a]


def find_model(resources_dir: str) -> Optional[str]:
    for name in MODEL_DIR_NAMES:
        path = os.path.join(resources_dir, name)
        if os.path.isdir(path):
            return path
    return None


class KeywordListener:
    def __init__(self, resources_dir: str, mic_index: Optional[int] = None, verbose: bool = False,
                 on_event: Optional[Callable[[dict], None]] = None):
        self.resources_dir = resources_dir
        self.mic_index = mic_index
        self.verbose = verbose
        self.on_event = on_event  # live events for the website (called from the audio thread)
        self.live_until = 0.0
        self.gain = 1.0
        self.min_conf = MIN_CONF
        self.highpass = True
        self.device_name = ""
        self.rate = 0
        self.overflows = 0
        self._clip_request = 0    # samples (16 kHz) still to record for the website
        self.all_words = False    # second recognizer for the free transcript (website toggle)
        self.notice = ""          # one-line message for the website (e.g. why all words turned off)
        self.phrases: "queue.Queue[str]" = queue.Queue()
        self.partial = ""
        self.running = False
        self.error: Optional[str] = None
        self.missing_words: list[str] = []
        self.level = 0.0          # recent peak input level, 0..1 (for the website's mic meter)
        self.last_text = ""       # last thing recognized (for the website)
        self.restarts = 0
        self._muted_until = 0.0
        self._muted = False
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    # ---- control -----------------------------------------------------------
    def start(self, retry_s: float = 10.0) -> bool:
        """Start listening; retry while the microphone is busy (e.g. a previous
        Juno still closing it)."""
        end = time.monotonic() + retry_s
        while True:
            if self._start_once():
                return True
            if time.monotonic() >= end or "not available" in (self.error or "") or "no Vosk" in (self.error or ""):
                return False
            time.sleep(1.0)

    def ensure_running(self) -> bool:
        """Restart the listener if its thread stopped (mic unplugged, audio error)."""
        if self.running:
            return True
        if self._thread and self._thread.is_alive():
            return False
        self.restarts += 1
        self._stop.clear()
        return self._start_once()

    def _start_once(self) -> bool:
        try:
            import numpy as np  # noqa: F401
            import sounddevice as sd  # noqa: F401
            from vosk import KaldiRecognizer, Model, SetLogLevel  # noqa: F401
        except Exception as e:
            self.error = f"vosk/sounddevice not available: {e}"
            return False
        model_path = find_model(self.resources_dir)
        if not model_path:
            self.error = f"no Vosk English model in {self.resources_dir}"
            return False
        self.error = None
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(model_path, ready), daemon=True, name="juno-listener")
        self._thread.start()
        ready.wait(timeout=20)
        return self.running

    def stop(self) -> None:
        self._stop.set()

    def mute(self, on: bool) -> None:
        """Mute while Juno speaks; unmuting keeps a short tail for echo."""
        if on:
            self._muted = True
        else:
            self._muted = False
            self._muted_until = time.monotonic() + MUTE_TAIL_S

    def is_muted(self) -> bool:
        return self._muted or time.monotonic() < self._muted_until

    def clear(self) -> None:
        while True:
            try:
                self.phrases.get_nowait()
            except queue.Empty:
                return

    def get(self, timeout: float) -> str:
        """Next recognized phrase, or "" after ``timeout`` seconds."""
        try:
            return self.phrases.get(timeout=max(0.0, timeout))
        except queue.Empty:
            return ""

    # ---- live mic (website) ----------------------------------------------
    def set_live(self, on: bool) -> None:
        self.live_until = time.monotonic() + LIVE_KEEPALIVE_S if on else 0.0

    def live(self) -> bool:
        return self.on_event is not None and time.monotonic() < self.live_until

    def set_options(self, gain: Optional[float] = None, min_conf: Optional[float] = None,
                    highpass: Optional[bool] = None) -> None:
        if gain is not None:
            self.gain = clamp(float(gain), GAIN_RANGE)
        if min_conf is not None:
            self.min_conf = clamp(float(min_conf), CONF_RANGE)
        if highpass is not None:
            self.highpass = bool(highpass)

    def request_clip(self, seconds: float) -> bool:
        """Record the next few seconds exactly as the recognizer gets them."""
        if not self.running:
            return False
        self._clip_request = int(clamp(float(seconds), (0.5, CLIP_MAX_S)) * TARGET_RATE)
        return True

    def _send(self, event: dict) -> None:
        if self.on_event:
            try:
                self.on_event(event)
            except Exception:
                pass

    def _send_clip(self, pcm: bytes) -> None:
        """Send a recording in small pieces (in a thread, so audio never stalls)."""
        import base64

        def go() -> None:
            import numpy as np
            x = np.frombuffer(pcm, np.int16).astype(np.float32)
            x = np.convolve(x, lowpass_taps(2), mode="same")[::2]  # 16 kHz -> 8 kHz
            small = np.clip(x, -32768, 32767).astype(np.int16).tobytes()
            data = base64.b64encode(wav_bytes(small, CLIP_RATE)).decode("ascii")
            cid = str(int(time.time() * 1000))
            parts = [data[i:i + CLIP_CHUNK_CHARS] for i in range(0, len(data), CLIP_CHUNK_CHARS)]
            for i, part in enumerate(parts):
                self._send({"type": "mic_clip", "id": cid, "part": i, "parts": len(parts), "data": part})
                time.sleep(CLIP_PART_GAP_S)

        threading.Thread(target=go, daemon=True, name="juno-clip").start()

    def alsa_capture(self, percent: Optional[int] = None) -> dict:
        """Read (and optionally set) the USB mic's hardware capture volume.

        Many USB mics boot at a low capture level; raising it in ALSA helps far
        more than software gain, because it happens before the audio is digitised.
        """
        import re
        import shutil
        import subprocess

        if not shutil.which("amixer"):
            return {"ok": False, "message": "amixer is not installed on the robot."}
        m = re.search(r"hw:(\d+)", self.device_name or "")
        card = m.group(1) if m else None
        base = ["amixer"] + (["-c", card] if card else [])

        def run(args: list) -> str:
            return subprocess.run(base + args, capture_output=True, text=True, timeout=4).stdout

        try:
            names = re.findall(r"Simple mixer control '([^']+)',(\d+)", run(["scontrols"]))
            controls = []
            for name, idx in names:
                ctl = f"{name},{idx}"
                out = run(["sget", ctl])
                if "cvolume" not in out:  # not a capture volume (e.g. an on/off switch)
                    continue
                if percent is not None:
                    pct = int(clamp(int(percent), (0, 100)))
                    run(["sset", ctl, f"{pct}%", "cap"])
                    out = run(["sget", ctl])
                cap_lines = [ln for ln in out.splitlines() if "Capture" in ln and "%" in ln]
                pcts = re.findall(r"\[(\d+)%\]", "\n".join(cap_lines) or out)
                controls.append({"name": name, "percent": int(pcts[0]) if pcts else None})
            if not controls:
                return {"ok": False, "card": card, "message": "No capture volume found for this mic."}
            return {"ok": True, "card": card, "controls": controls}
        except Exception as e:
            return {"ok": False, "card": card, "message": f"amixer failed: {e}"}

    # ---- recognition helpers ------------------------------------------------
    @staticmethod
    def _confident_text(result: dict, min_conf: float = MIN_CONF) -> str:
        """The phrase, or "" if Vosk was unsure about any word in it.

        All or nothing: dropping just the unsure words can invent an answer
        (a shaky "i'm" + "done" became "done" in testing).
        """
        words = result.get("result")
        if words is None:  # older Vosk without word details
            return clean_words(result.get("text", ""))
        if any(w.get("conf", 1.0) < min_conf for w in words):
            return ""
        return " ".join(w["word"] for w in words if w.get("word") != "[unk]")

    @staticmethod
    def _word_confs(result: dict) -> list:
        """[{"w": word, "c": confidence}, ...] for the website."""
        words = result.get("result")
        if words is None:
            return [{"w": w, "c": None} for w in result.get("text", "").split()]
        return [{"w": w.get("word", ""), "c": round(float(w.get("conf", 1.0)), 2)} for w in words]

    def _emit(self, text: str, how: str, words: Optional[list] = None) -> None:
        self.last_text = text
        if self.verbose:
            print(f"[Juno] heard ({how}): {text}", flush=True)
        self.phrases.put(text)
        if self.live():
            self._send({"type": "hear", "src": "robot", "kind": how, "text": text, "words": words or []})

    # ---- audio thread ------------------------------------------------------
    def _run(self, model_path: str, ready: threading.Event) -> None:
        import numpy as np
        import sounddevice as sd
        from vosk import KaldiRecognizer, Model, SetLogLevel

        try:
            SetLogLevel(-1)
            model = Model(model_path)
            grammar = GRAMMAR
            try:  # drop phrases with words this model doesn't know (they'd never be heard)
                finder = getattr(model, "find_word", None) or getattr(model, "vosk_model_find_word")
                known = lambda w: finder(w) != -1  # noqa: E731
                self.missing_words = sorted({w for ph in GRAMMAR for w in ph.split() if not known(w)})
                grammar = [ph for ph in GRAMMAR if all(known(w) for w in ph.split())]
            except Exception:
                pass
            rec = KaldiRecognizer(model, TARGET_RATE, json.dumps(grammar + ["[unk]"]))
            rec.SetWords(True)  # per-word confidence in final results
            dev = sd.query_devices(self.mic_index, "input") if self.mic_index is not None else sd.query_devices(kind="input")
            self.device_name = str(dev.get("name", ""))
            native = int(dev.get("default_samplerate") or 48000)
            step = max(1, round(native / TARGET_RATE))
            rate = TARGET_RATE * step  # e.g. 48000 -> keep every 3rd sample after averaging
            self.rate = rate
            # latency: PortAudio keeps this much audio waiting for us, so a short hiccup
            # elsewhere on the robot (drawing the face, loading speech) no longer loses words.
            stream = sd.InputStream(device=self.mic_index, channels=1, samplerate=rate, dtype="float32",
                                    blocksize=int(rate * 0.1), latency=STREAM_BUFFER_S)
            stream.start()
        except Exception as e:
            self.error = f"microphone/Vosk start failed: {e}"
            ready.set()
            return

        try:
            from scipy.signal import lfilter
            hp_b, hp_a = highpass_coeffs(rate)
        except Exception:
            lfilter = None
        hp_state = np.zeros(1)
        taps = lowpass_taps(step) if step > 1 else None
        tail = np.zeros(len(taps) - 1, np.float32) if taps is not None else None
        self.running = True
        ready.set()
        was_muted = False
        suppress = False  # after an instant hit, ignore the rest of that phrase (until Vosk's end-of-phrase)
        open_rec = None   # free (no word list) recognizer, only while the website's Live Mic tab is open
        open_failed = False
        sent_partial = ""
        last_partial_at = 0.0
        drops: list = []  # times audio was dropped while "all words" was on
        last_raw: list = []
        stable = quiet = 0
        speech_rms = 0.0
        last_level = 0.0
        clip: list = []
        clip_left = 0
        try:
            while not self._stop.is_set():
                data, overflowed = stream.read(int(rate * 0.1))
                if overflowed:
                    self.overflows += 1  # audio was dropped: the robot fell behind
                    if open_rec:
                        now_t = time.monotonic()
                        drops = [t for t in drops if now_t - t < ALL_WORDS_WINDOW_S] + [now_t]
                        if len(drops) >= ALL_WORDS_MAX_DROPS:
                            self.all_words, open_rec, drops = False, None, []
                            self.notice = ("Turned off \"all words\": the robot was dropping audio. "
                                           "Juno's own words are still recognized.")
                            self._send({"type": "mic_notice", "message": self.notice})
                mono = data[:, 0].astype(np.float32)
                raw_peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
                if self.highpass and lfilter is not None:
                    mono, hp_state = lfilter(hp_b, hp_a, mono, zi=hp_state)
                    mono = mono.astype(np.float32)
                if self.gain != 1.0:
                    mono = mono * self.gain
                peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
                clipped = peak >= 0.99
                self.level = max(min(peak, 1.0), self.level * 0.9)
                if step > 1:
                    # proper anti-alias filter, carrying the filter state across blocks
                    x = np.concatenate([tail, mono])
                    tail = x[-(len(taps) - 1):]
                    mono = np.convolve(x, taps, mode="valid")[::step]
                pcm = (np.clip(mono, -1, 1) * 32767).astype(np.int16).tobytes()
                # Has the speaker stopped? (loudness well below the recent speech level)
                rms = float(np.sqrt(np.mean(np.square(mono)))) if len(mono) else 0.0
                speech_rms = max(rms, speech_rms * 0.97)
                quiet = quiet + 1 if rms < 0.2 * speech_rms else 0

                if self._clip_request:  # website asked for a recording
                    clip_left, self._clip_request, clip = self._clip_request, 0, []
                if clip_left > 0:
                    clip.append(pcm)
                    clip_left -= len(pcm) // 2
                    if clip_left <= 0:
                        self._send_clip(b"".join(clip))
                        clip = []

                muted = self.is_muted()
                live = self.live()
                now = time.monotonic()
                if live and now - last_level >= LEVEL_REPORT_S:
                    last_level = now
                    self._send({"type": "mic_level", "level": round(min(peak, 1.0), 3),
                                "raw": round(raw_peak, 3), "gain": self.gain, "clip": clipped,
                                "muted": muted, "overflows": self.overflows})
                if muted:
                    if not was_muted:
                        rec.Reset()  # drop anything half-heard before Juno started talking
                        if open_rec:
                            open_rec.Reset()
                    was_muted = True
                    continue
                was_muted = False

                # Everything the mic hears, not just Juno's words: only when asked for on
                # the website (costs about 4x the CPU of the keyword recognizer).
                want_all = live and self.all_words
                if want_all and open_rec is None and not open_failed:
                    try:
                        open_rec = KaldiRecognizer(model, TARGET_RATE)
                        self.notice = ""
                    except Exception:
                        open_failed = True
                elif not want_all:
                    open_rec = None
                if open_rec and open_rec.AcceptWaveform(pcm):
                    text = clean_words(json.loads(open_rec.Result()).get("text", ""))
                    if text:
                        self._send({"type": "hear", "src": "robot", "kind": "open", "text": text})

                if rec.AcceptWaveform(pcm):
                    result = json.loads(rec.Result())
                    text = self._confident_text(result, self.min_conf)
                    if text and not suppress:
                        self._emit(text, "final", self._word_confs(result))
                    elif not text and live and not suppress:
                        words = self._word_confs(result)
                        real = [w for w in words if w["w"] and w["w"] != "[unk]"]
                        if real:  # a Juno word, but Vosk wasn't sure enough to act on it
                            self._send({"type": "hear", "src": "robot", "kind": "rejected",
                                        "text": " ".join(w["w"] for w in real), "words": words,
                                        "min_conf": self.min_conf})
                        elif words:  # speech, but none of Juno's words
                            self._send({"type": "hear", "src": "robot", "kind": "unk", "text": ""})
                    suppress = False
                    sent_partial = ""
                    last_raw, stable = [], 0
                elif not suppress:
                    raw = json.loads(rec.PartialResult()).get("partial", "").split()
                    self.partial = clean_words(" ".join(raw))
                    if (live and self.partial and self.partial != sent_partial
                            and now - last_partial_at >= PARTIAL_REPORT_S):
                        sent_partial, last_partial_at = self.partial, now
                        self._send({"type": "hear", "src": "robot", "kind": "partial", "text": self.partial})
                    stable = stable + 1 if raw == last_raw else 0
                    last_raw = raw
                    if (raw and raw[-1] in INSTANT and instant_ok(raw) and stable >= INSTANT_STABLE_BLOCKS
                            and quiet >= INSTANT_QUIET_BLOCKS):
                        self._emit(self.partial, "instant")
                        # Never Reset() here: restarting mid-sentence makes Vosk force the
                        # rest of the sentence onto list words (it turned "another one"
                        # into a false "done"). Just ignore the rest of this phrase.
                        suppress = True
                        self.partial = ""
        except Exception as e:
            self.error = f"listener stopped: {e}"
        finally:
            self.running = False
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
