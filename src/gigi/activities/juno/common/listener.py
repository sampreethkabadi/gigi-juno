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
from typing import Optional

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

def lowpass_taps(step: int, n: int = 63):
    """Windowed-sinc low-pass for downsampling by ``step`` (cutoff just under the new Nyquist)."""
    import numpy as np
    k = np.arange(n) - (n - 1) / 2
    fc = 0.45 / step
    h = 2 * fc * np.sinc(2 * fc * k) * np.hamming(n)
    return (h / h.sum()).astype("float32")


MODEL_DIR_NAMES = ("vosk-model-small-en-us-0.15", "vosk-model-small-en-us", "vosk-model-en-us-0.22-lgraph")
TARGET_RATE = 16000
MUTE_TAIL_S = 0.8  # keep ignoring audio this long after Juno stops speaking (room echo)


def find_model(resources_dir: str) -> Optional[str]:
    for name in MODEL_DIR_NAMES:
        path = os.path.join(resources_dir, name)
        if os.path.isdir(path):
            return path
    return None


class KeywordListener:
    def __init__(self, resources_dir: str, mic_index: Optional[int] = None, verbose: bool = False):
        self.resources_dir = resources_dir
        self.mic_index = mic_index
        self.verbose = verbose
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

    @staticmethod
    def _confident_text(result: dict) -> str:
        """The phrase, or "" if Vosk was unsure about any word in it.

        All or nothing: dropping just the unsure words can invent an answer
        (a shaky "i'm" + "done" became "done" in testing).
        """
        words = result.get("result")
        if words is None:  # older Vosk without word details
            return " ".join(result.get("text", "").replace("[unk]", " ").split())
        if any(w.get("conf", 1.0) < MIN_CONF for w in words):
            return ""
        return " ".join(w["word"] for w in words if w.get("word") != "[unk]")

    def _emit(self, text: str, how: str) -> None:
        self.last_text = text
        if self.verbose:
            print(f"[Juno] heard ({how}): {text}", flush=True)
        self.phrases.put(text)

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
            native = int(dev.get("default_samplerate") or 48000)
            step = max(1, round(native / TARGET_RATE))
            rate = TARGET_RATE * step  # e.g. 48000 -> keep every 3rd sample after averaging
            stream = sd.InputStream(device=self.mic_index, channels=1, samplerate=rate, dtype="float32",
                                    blocksize=int(rate * 0.1))
            stream.start()
        except Exception as e:
            self.error = f"microphone/Vosk start failed: {e}"
            ready.set()
            return

        taps = lowpass_taps(step) if step > 1 else None
        tail = np.zeros(len(taps) - 1, np.float32) if taps is not None else None
        self.running = True
        ready.set()
        was_muted = False
        suppress = False  # after an instant hit, ignore the rest of that phrase (until Vosk's end-of-phrase)
        try:
            while not self._stop.is_set():
                data, _ = stream.read(int(rate * 0.1))
                muted = self.is_muted()
                if muted:
                    if not was_muted:
                        rec.Reset()  # drop anything half-heard before Juno started talking
                    was_muted = True
                    continue
                was_muted = False
                mono = data[:, 0]
                peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
                self.level = max(peak, self.level * 0.9)
                if step > 1:
                    # proper anti-alias filter, carrying the filter state across blocks
                    x = np.concatenate([tail, mono.astype(np.float32)])
                    tail = x[-(len(taps) - 1):]
                    mono = np.convolve(x, taps, mode="valid")[::step]
                pcm = (np.clip(mono, -1, 1) * 32767).astype(np.int16).tobytes()
                if rec.AcceptWaveform(pcm):
                    text = self._confident_text(json.loads(rec.Result()))
                    if text and not suppress:
                        self._emit(text, "final")
                    suppress = False
                elif not suppress:
                    self.partial = " ".join(json.loads(rec.PartialResult()).get("partial", "").replace("[unk]", " ").split())
                    words = self.partial.split()
                    if words and words[-1] in INSTANT:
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
