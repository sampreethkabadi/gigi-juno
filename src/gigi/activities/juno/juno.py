"""Juno: a gesture-led medication routine for children (I440/540 Group 7).

Run on the robot through the daemon (``run juno``) or directly::

    python -u src/gigi/activities/juno/juno.py

The routine follows section 3.7 of the Juno design plan:

1. Wait for the dose window (a scheduled time, or "Start dose now" from the console).
2. Greet with a wave, then offer a choice: now, or later. "Later" waits once,
   then offers again. It never counts as ignoring Juno.
3. "Juno's turn": Juno models the routine, then points to the medicine.
4. Wait for "done" (prompt 1). In photo mode, take one photo at that moment.
5. Confirmed: high five, streak +1, log entry.
   Not confirmed: one silent reminder on the screen (prompt 2). Still nothing:
   go quiet, privately alert the caregiver, log "not confirmed".

Juno never repeats itself louder and never uses more than two child-facing
prompts. It never logs a dose as taken unless it heard "done" or the operator
pressed "child said done".

The file has two parts:
  * ``JunoBrain``: the routine. It only talks to a small adapter interface, so
    it can be tested on any computer (see tests/test_juno.py).
  * ``GigiAdapter`` + ``main()``: connect the routine to Gigi's real voice,
    motors, screen, microphone and camera. Imported lazily so tests don't need
    the robot's libraries.

Communication with the Juno Console (through the daemon):
  * Events go out as stdout lines: ``JUNO_EVENT {json}``.
  * Operator commands come in as JSON over UDP on 127.0.0.1:5011.
"""

from __future__ import annotations

import base64
import collections
import datetime as dt
import json
import os
import queue
import re
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

CONTROL_PORT = int(os.environ.get("JUNO_CONTROL_PORT", "5011"))
EVENT_PREFIX = "JUNO_EVENT "

# Seconds. "demo" keeps the demo short; "real" matches the design plan.
TIMINGS = {
    "demo": {"choose": 12, "later": 15, "confirm": 20, "silent": 20},
    "real": {"choose": 30, "later": 300, "confirm": 600, "silent": 600},
}
LISTEN_CHUNK = 5.0  # fallback listening window; the always-on listener uses 1 s
EYE_DROP_LIMIT = 3       # dropped-audio events while drawing eyes...
EYE_DROP_WINDOW_S = 30.0 # ...within this time pause the eyes while listening
MUTE_TAIL_S = 0.8        # same as common/listener.py: ignore echo this long after Juno speaks
LIVE_KEEPALIVE_S = 45.0  # same as common/listener.py: Live Mic tab keepalive

DEFAULT_CONFIG: dict[str, Any] = {
    "mode": "voice",  # "voice" (camera off) | "photo" (camera: sip check + one photo)
    "face": "pup",  # "pup" | "cat" | "bear"
    "demo_timing": True,
    "dose_times": {"morning": "08:00", "bedtime": "20:00"},
    "auto_schedule": False,  # demo: start doses from the console only
    "ask_face_on_boot": True,  # at power-on, the child picks pup / cat / bear
    "child_name": "",
    "volume": 200,  # percent; speech is boosted in software (HDMI speaker has no mixer)
}

FACES = ("pup", "cat", "bear")  # drawn by common/faces.py as juno_pup / juno_cat / juno_bear

LINES = {
    "boot": "Hi{name}! I'm Juno.",
    "greet_morning": "Good morning{name}! It's medicine time.",
    "greet_bedtime": "Good evening{name}! It's medicine time.",
    "choose": "Do you want to take it now, or after your last bite?",
    "later_ok": "Okay. I'll wait for you.",
    "offer_again": "Ready now?",
    "my_turn": "Watch me first!",
    "gulp": "Gulp! Yum.",
    "your_turn": "Your turn! Take your medicine, then say done.",
    "your_turn_camera": "Your turn! Take your medicine. I'll watch for your sip.",
    "saw_sip": "I saw you take it!",
    "celebrate_1": "High five{name}! That's one day in a row.",
    "celebrate_n": "High five{name}! That's {n} days in a row.",
    "celebrate_same_day": "High five{name}! Great job.",
    "photo": "Hold still for one picture.",
    "ask_face": "Which face do you want today? Pup, cat, or bear?",
    "ask_face_boot": "Pick my face for today! Pup, cat, or bear?",
    "face_pup": "Woof! I'm a pup now.",
    "face_cat": "Meow! I'm a cat now.",
    "face_bear": "Hi! I'm a bear now.",
    "face_none": "Okay, I'll keep this face.",
}

SILENT_TEXT = "Medicine time\n\nSay \"done\" when\nyou're finished"

# Text cards drawn over the face (plain ASCII: the robot's OpenCV font has no emoji).
CARDS = {
    "greet": "Medicine time!",
    "choose": "Now   or   later?",
    "later": "Okay! I'll wait.",
    "offer_again": "Ready?",
    "my_turn": "My turn!",
    "your_turn": "Your turn!",
}


# --------------------------------------------------------------------------
# Gestures (Table 2 of the design plan)
# --------------------------------------------------------------------------
# Kept here, not in gesture_definitions.py, so the professor's fleet updater
# (which overwrites src/gigi files) can't remove them. Registered into Gigi's
# shared BASIC_GESTURES table when Juno starts.
# Signs follow Gigi's existing gestures: +right_shoulder raises the right arm,
# +neck looks left, +torso turns left; left-arm values are mirrored. The
# medicine is assumed to sit to Juno's right. Holds repeat values on purpose.
# STARTER VALUES: tune on the calibrated robot.

JUNO_GESTURE_DEFS: dict[str, list[dict[str, Any]]] = {}

JUNO_GESTURE_DEFS["juno_hello"] = [
    {"time": 0.5, "motors": {"right_shoulder": 0.7, "right_elbow": 0.0, "neck": 0.0}},
    {"time": 0.9, "motors": {"right_elbow": -0.5}},
    {"time": 1.3, "motors": {"right_elbow": 0.5}},
    {"time": 1.7, "motors": {"right_elbow": -0.5}},
    {"time": 2.1, "motors": {"right_elbow": 0.0}},
    {"time": 2.7, "motors": {"right_shoulder": 0.0}},
]

# Arm and gaze toward the medicine together, held so the child can follow it.
JUNO_GESTURE_DEFS["juno_point"] = [
    {"time": 0.8, "motors": {"right_shoulder": 0.4, "right_elbow": 0.3, "neck": -0.5, "torso": -0.2}},
    {"time": 2.3, "motors": {"right_shoulder": 0.4, "right_elbow": 0.3, "neck": -0.5, "torso": -0.2}},
    {"time": 3.0, "motors": {"right_shoulder": 0.0, "right_elbow": 0.0, "neck": 0.0, "torso": 0.0}},
]

# Left arm offers option one, right arm offers option two; head follows each.
JUNO_GESTURE_DEFS["juno_choose"] = [
    {"time": 0.8, "motors": {"left_shoulder": -0.4, "neck": 0.5}},
    {"time": 1.6, "motors": {"left_shoulder": -0.4, "neck": 0.5}},
    {"time": 2.1, "motors": {"left_shoulder": 0.0, "neck": 0.0}},
    {"time": 2.9, "motors": {"right_shoulder": 0.4, "neck": -0.5}},
    {"time": 3.7, "motors": {"right_shoulder": 0.4, "neck": -0.5}},
    {"time": 4.3, "motors": {"right_shoulder": 0.0, "neck": 0.0}},
]

# "Juno's turn": hand comes to the chest and the head looks at the hand.
JUNO_GESTURE_DEFS["juno_my_turn"] = [
    {"time": 0.8, "motors": {"right_shoulder": 0.3, "right_elbow": -0.6, "neck": -0.3}},
    {"time": 2.0, "motors": {"right_shoulder": 0.3, "right_elbow": -0.6, "neck": -0.3}},
    {"time": 2.6, "motors": {"right_shoulder": 0.0, "right_elbow": 0.0, "neck": 0.0}},
]

# Calm pause: one forearm forward and still, body facing the child.
JUNO_GESTURE_DEFS["juno_wait"] = [
    {"time": 1.0, "motors": {"right_elbow": 0.4, "torso": 0.0, "neck": 0.0}},
    {"time": 3.0, "motors": {"right_elbow": 0.4, "torso": 0.0, "neck": 0.0}},
    {"time": 3.8, "motors": {"right_elbow": 0.0}},
]

# Arm up and held for about three seconds.
JUNO_GESTURE_DEFS["juno_high_five"] = [
    {"time": 0.6, "motors": {"right_shoulder": 0.8, "right_elbow": 0.0}},
    {"time": 3.6, "motors": {"right_shoulder": 0.8, "right_elbow": 0.0}},
    {"time": 4.3, "motors": {"right_shoulder": 0.0}},
]


DEFAULT_GESTURE_DEFS = json.loads(json.dumps(JUNO_GESTURE_DEFS))  # pristine copy for "reset"
MOTOR_NAMES = ("neck", "torso", "left_shoulder", "right_shoulder", "left_elbow", "right_elbow")
MAX_FRAMES, MAX_SECONDS = 24, 12.0


def clean_frames(frames: Any) -> list[dict[str, Any]]:
    """Validate keyframes from the website. Clamps values to [-1, 1]; raises ValueError."""
    if not isinstance(frames, list) or not frames or len(frames) > MAX_FRAMES:
        raise ValueError(f"a gesture needs 1 to {MAX_FRAMES} keyframes")
    out, last = [], -1.0
    for f in frames:
        if not isinstance(f, dict):
            raise ValueError("each keyframe must be an object")
        t = float(f.get("time", -1))
        if not (0.0 < t <= MAX_SECONDS) or t <= last:
            raise ValueError(f"keyframe times must increase, between 0 and {MAX_SECONDS} s")
        motors = {}
        for m, v in (f.get("motors") or {}).items():
            if m not in MOTOR_NAMES:
                raise ValueError(f"unknown motor: {m}")
            motors[m] = round(max(-1.0, min(1.0, float(v))), 3)
        out.append({"time": round(t, 2), "motors": motors})
        last = t
    return out


def load_gesture_overrides(folder: Optional[Path]) -> None:
    """Apply gestures tuned on the website (data/juno/gestures.json)."""
    if not folder:
        return
    path = Path(folder) / "gestures.json"
    try:
        if path.exists():
            for name, frames in json.loads(path.read_text()).items():
                if name in JUNO_GESTURE_DEFS:
                    JUNO_GESTURE_DEFS[name] = clean_frames(frames)
    except Exception as e:
        print(f"[Juno] Ignoring bad gestures.json: {e}", flush=True)


def save_gesture_overrides(folder: Optional[Path]) -> None:
    if not folder:
        return
    changed = {k: v for k, v in JUNO_GESTURE_DEFS.items() if v != DEFAULT_GESTURE_DEFS.get(k)}
    Path(folder).mkdir(parents=True, exist_ok=True)
    (Path(folder) / "gestures.json").write_text(json.dumps(changed, indent=2))


def register_gestures(table: Optional[dict] = None) -> dict:
    """Add Juno's gestures to Gigi's shared gesture table (same dict object)."""
    if table is None:
        from gigi.expression.gesture_definitions import BASIC_GESTURES as table
    table.update(JUNO_GESTURE_DEFS)
    return table


# --------------------------------------------------------------------------
# Words
# --------------------------------------------------------------------------

def classify(text: str) -> Optional[str]:
    """Map a transcript to: done, yes, now, later, pup, cat, bear (or None).

    "yes" is its own answer: it means "done" when Juno asked whether the child
    took the medicine, and "now" when Juno offered a choice (see ``resolve``).
    """
    t = (text or "").lower()
    words = set(re.findall(r"[a-z']+", t))
    if not words:
        return None
    if re.search(r"\bnot(\s+\w+)?\s+(done|finished)\b", t) or "not yet" in t \
            or words & {"didn't", "didnt", "haven't", "havent"}:
        return None  # never let a "not done" count as done
    if words & {"done", "finished", "finish", "did", "took"} or "all done" in t:
        return "done"
    if "not now" in t or words & {"later", "wait", "after", "no"}:
        return "later"
    if words & {"yes", "yeah", "yep", "yup", "okay", "ok", "sure"}:
        return "yes"
    if words & {"now", "ready"}:
        return "now"
    face_words = {"pup": {"pup", "puppy", "dog", "doggy", "doggie"},
                  "cat": {"cat", "kitty", "kitten"},
                  "bear": {"bear", "teddy"}}
    for face, names in face_words.items():
        if words & names:
            return face
    return None


YES_AFTER_S = 3.0  # a "yes" right after "Your turn!" is agreement, not "I finished"
DONE_AFTER_S = 1.5  # ignore "done" right after Juno says "...then say done" (its own echo)
MIC_REPORT_S = 2.0  # how often the website's mic meter is updated while listening


def resolve(word: Optional[str], wanted: set[str], yes_means_done: bool = True) -> Optional[str]:
    """Interpret "yes" for the current question."""
    if word == "yes":
        if "done" in wanted and "now" not in wanted:
            return "done" if yes_means_done else None
        if "now" in wanted:
            return "now"
    return word if word in wanted else None


# --------------------------------------------------------------------------
# State that survives restarts (streak, log, settings)
# --------------------------------------------------------------------------

class JunoStore:
    def __init__(self, folder: Optional[Path]):
        self.folder = folder
        self.config = dict(DEFAULT_CONFIG)
        self.streak = 0
        self.last_confirmed_day: Optional[str] = None
        self.log: list[dict[str, Any]] = []
        self.done_today: dict[str, str] = {}  # dose -> date it last ran
        # Medicine count kept by the parent: doses left in the bottle, and the
        # latest hand count ("count check") compared with what Juno logged.
        self.supply: dict[str, Any] = {"doses_left": None, "refilled_at": None, "refill_amount": None,
                                       "last_check": None}
        self._load()

    def _path(self, name: str) -> Optional[Path]:
        return self.folder / name if self.folder else None

    def _load(self) -> None:
        cfg, st = self._path("config.json"), self._path("state.json")
        try:
            if cfg and cfg.exists():
                self.config.update(json.loads(cfg.read_text()))
            if st and st.exists():
                d = json.loads(st.read_text())
                self.streak = int(d.get("streak", 0))
                self.last_confirmed_day = d.get("last_confirmed_day")
                self.log = list(d.get("log", []))[-200:]
                self.done_today = dict(d.get("done_today", {}))
                self.supply.update(d.get("supply", {}) or {})
        except Exception as e:  # a corrupt file must never stop the routine
            print(f"[Juno] Could not load saved state: {e}", flush=True)

    def save(self) -> None:
        if not self.folder:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._path("config.json").write_text(json.dumps(self.config, indent=2))
            self._path("state.json").write_text(json.dumps({
                "streak": self.streak,
                "last_confirmed_day": self.last_confirmed_day,
                "log": self.log[-200:],
                "done_today": self.done_today,
                "supply": self.supply,
            }, indent=2))
        except Exception as e:
            print(f"[Juno] Could not save state: {e}", flush=True)

    def record(self, dose: str, confirmed: bool, how: str, prompts: int, today: dt.date,
               when: Optional[dt.datetime] = None) -> tuple[dict, bool]:
        """Log a dose. Returns (entry, streak_increased)."""
        day = today.isoformat()
        increased = False
        if confirmed:
            if self.last_confirmed_day != day:
                yesterday = (today - dt.timedelta(days=1)).isoformat()
                self.streak = self.streak + 1 if self.last_confirmed_day == yesterday else 1
                self.last_confirmed_day = day
                increased = True
        else:
            self.streak = 0
            self.last_confirmed_day = None
        if confirmed and isinstance(self.supply.get("doses_left"), int):
            self.supply["doses_left"] = max(0, self.supply["doses_left"] - 1)
        entry = {
            "id": f"{int(time.time() * 1000) % 10**10:x}{len(self.log):x}",
            "time": (when or dt.datetime.now()).isoformat(timespec="seconds"),
            "dose": dose,
            "result": "confirmed" if confirmed else "not_confirmed",
            "mode": how,
            "prompts": prompts,
        }
        self.log.append(entry)
        self.done_today[dose] = day
        self.save()
        return entry, increased

    # ---- medicine count ----
    def doses_per_day(self) -> int:
        return max(1, len(self.config.get("dose_times") or {}) or 1)

    def refill(self, doses: int, when: dt.datetime) -> None:
        self.supply.update({"doses_left": int(doses), "refill_amount": int(doses),
                            "refilled_at": when.isoformat(timespec="seconds"), "last_check": None})
        self.save()

    def count_check(self, counted: int, when: dt.datetime) -> dict[str, Any]:
        """Compare the parent's hand count with what Juno expects.

        diff > 0: more medicine left than expected -> some doses Juno logged as
                  taken may not have been taken.
        diff < 0: less left than expected -> doses taken without Juno, or lost.
        """
        expected = self.supply.get("doses_left")
        check = {"time": when.isoformat(timespec="seconds"), "counted": int(counted),
                 "expected": expected, "diff": None if expected is None else int(counted) - int(expected)}
        self.supply["last_check"] = check
        self.supply["doses_left"] = int(counted)
        self.save()
        return check

    def supply_summary(self, today: dt.date) -> dict[str, Any]:
        left = self.supply.get("doses_left")
        runs_out = None
        if isinstance(left, int):
            runs_out = (today + dt.timedelta(days=left // self.doses_per_day())).isoformat()
        return {"type": "supply", "doses_left": left, "per_day": self.doses_per_day(),
                "runs_out": runs_out, "refill_amount": self.supply.get("refill_amount"),
                "refilled_at": self.supply.get("refilled_at"), "last_check": self.supply.get("last_check")}

    def parent_confirm(self, entry_id: str) -> Optional[dict]:
        for e in self.log:
            if e.get("id") == entry_id:
                e["parent_confirmed"] = True
                self.save()
                return e
        return None


# --------------------------------------------------------------------------
# The routine
# --------------------------------------------------------------------------

class Stopped(Exception):
    """Raised to end the activity (operator Stop or SIGTERM)."""


class JunoBrain:
    """Routine logic. ``robot`` must provide:

    say(text, gesture=None), gesture(name), listen(seconds) -> str,
    show_text(text or None), take_photo() -> base64 JPEG or None, idle(seconds)
    """

    def __init__(self, robot: Any, store: JunoStore, emit: Callable[[dict], None],
                 commands: "queue.Queue[dict]", clock: Callable[[], float] = time.monotonic,
                 today: Optional[Callable[[], dt.date]] = None, listen_chunk: float = LISTEN_CHUNK):
        self.robot = robot
        self.store = store
        self.emit = emit
        self.commands = commands
        self.clock = clock
        # The robot has no internet, so its clock can be weeks off. Every console
        # command carries the laptop's local time; we keep the difference.
        self.clock_offset = dt.timedelta(0)
        self.today = today or (lambda: self.now().date())
        self.listen_chunk = listen_chunk
        self.state = "idle"
        self.prompts = 0
        self.dose = "morning"
        self._pending_word: Optional[str] = None
        self._pending_from_operator = False
        self._remote_heard: "collections.deque[str]" = collections.deque(maxlen=5)
        self._start_requested: Optional[str] = None
        self._force_alert = False
        self.stopped = False
        self.home_flag_path: Optional[Path] = None  # main() points this at <project>/.juno_home
        self.mic_status = {"type": "mic", "mode": getattr(robot, "listen_mode", "fallback"),
                           "detail": getattr(robot, "listen_detail", "")}
        if getattr(robot, "listen_chunk", None):
            self.listen_chunk = robot.listen_chunk

    # ---- helpers -----------------------------------------------------------
    @property
    def t(self) -> dict[str, float]:
        return TIMINGS["demo" if self.store.config.get("demo_timing", True) else "real"]

    def now(self) -> dt.datetime:
        return dt.datetime.now() + self.clock_offset

    def sync_clock(self, console_now: Any) -> None:
        """Adopt the console laptop's local time (ISO string, no timezone)."""
        try:
            console = dt.datetime.fromisoformat(str(console_now)[:19])
        except (TypeError, ValueError):
            return
        self.clock_offset = console - dt.datetime.now()

    def _r(self, method: str, *args: Any) -> Any:
        """Call an optional robot feature (cards, ear icon, sip check) if it exists."""
        fn = getattr(self.robot, method, None)
        return fn(*args) if callable(fn) else None

    def card(self, text: Optional[str]) -> None:
        self._r("card", text)

    def name_part(self) -> str:
        """", Maya" when a child's name is set, else "" (for "Hi{name}!")."""
        name = (self.store.config.get("child_name") or "").strip()
        return f", {name}" if name else ""

    def set_state(self, state: str) -> None:
        self.state = state
        self.emit({"type": "state", "state": state, "prompts": self.prompts, "dose": self.dose})

    def handle_command(self, cmd: dict) -> None:
        """Apply one operator command. Called between robot actions."""
        if cmd.get("now"):
            self.sync_clock(cmd["now"])
        action = cmd.get("action")
        if action == "input":
            word = str(cmd.get("word", "")).lower()
            if word in ("done", "now", "later", "no", "yes") or word in FACES:
                self._pending_word = "later" if word == "no" else word
                self._pending_from_operator = True
        elif action == "heard_remote":
            # Words heard by the laptop's mic (or AirPods) through the website.
            # Treated exactly like the robot's own mic: same word matching, same
            # echo guard, logged as voice. Ignored if they came in while Juno talked.
            text = " ".join(str(cmd.get("text", "")).lower().split())[:80]
            source = str(cmd.get("source") or "laptop")[:20]
            if text:
                if self._r("was_speaking", cmd.get("_rx")):
                    self.emit({"type": "hear", "src": source, "kind": "ignored", "text": text})
                else:
                    self._remote_heard.append(text)
                    self.emit({"type": "hear", "src": source, "kind": "remote", "text": text})
        elif action in ("transcript", "mic_set", "mic_record", "mic_hw"):
            if action == "mic_set":
                for key, conf in (("gain", "mic_gain"), ("min_conf", "mic_min_conf"), ("highpass", "mic_highpass")):
                    if cmd.get(key) is not None:
                        self.store.config[conf] = cmd[key]
                self.store.save()
            reply = self._r("mic_command", action, cmd)
            if isinstance(reply, dict):
                self.emit(reply)
            self.emit_mic()
        elif action == "start_dose":
            self._start_requested = str(cmd.get("dose") or "morning")
        elif action == "alert":
            self._force_alert = True
        elif action == "gesture" and cmd.get("name"):
            self.robot.gesture(str(cmd["name"]))
        elif action == "say" and cmd.get("text"):
            self.robot.say(str(cmd["text"])[:200], cmd.get("gesture"))
        elif action == "set":
            changed = False
            if cmd.get("mode") in ("voice", "photo"):
                self.store.config["mode"] = cmd["mode"]
                changed = True
            if cmd.get("face") in FACES:
                self._pending_word, self._pending_from_operator = cmd["face"], True  # answers "Pup, cat, or bear?"
                if cmd["face"] != self.store.config.get("face"):
                    self.store.config["face"] = cmd["face"]
                    self.robot.set_face(cmd["face"])
                    changed = True
            if isinstance(cmd.get("demo_timing"), bool):
                self.store.config["demo_timing"] = cmd["demo_timing"]
                changed = True
            if isinstance(cmd.get("child_name"), str):
                self.store.config["child_name"] = re.sub(r"[^A-Za-z '\-]", "", cmd["child_name"])[:24].strip()
                changed = True
            if isinstance(cmd.get("home"), bool):
                self.set_home(cmd["home"])
                changed = True
            if isinstance(cmd.get("volume"), (int, float)) and not isinstance(cmd.get("volume"), bool):
                self.store.config["volume"] = int(min(300, max(50, round(cmd["volume"]))))
                changed = True
            if changed:
                self.store.save()
                self.emit_config()
        elif action == "hello":
            # A console just connected (maybe after Juno started at power-on):
            # send everything it needs to show the current picture.
            if self.state in ("waiting_window", "done", "idle"):
                self.emit({"type": "ready"})
            else:
                self.emit({"type": "state", "state": self.state, "prompts": self.prompts, "dose": self.dose})
            self.emit_config()
            self.emit_gestures()
            self.emit({"type": "streak", "streak": self.store.streak})
            self.emit(self.store.supply_summary(self.today()))
            self.emit({"type": "log_full", "entries": self.store.log[-60:]})
            self.emit(dict(self.mic_status))
        elif action == "set_supply":
            try:
                doses = int(cmd.get("doses"))
                assert 0 <= doses <= 1000
            except Exception:
                self.emit({"type": "error", "message": "Doses must be a number from 0 to 1000."})
                return
            self.store.refill(doses, self.now())
            self.emit(self.store.supply_summary(self.today()))
        elif action == "count_check":
            try:
                counted = int(cmd.get("counted"))
                assert 0 <= counted <= 1000
            except Exception:
                self.emit({"type": "error", "message": "The count must be a number from 0 to 1000."})
                return
            self.store.count_check(counted, self.now())
            self.emit(self.store.supply_summary(self.today()))
        elif action == "parent_confirm":
            e = self.store.parent_confirm(str(cmd.get("id", "")))
            if e:
                self.emit({"type": "log_update", "id": e["id"], "parent_confirmed": True})
        elif action == "get_gestures":
            self.emit_gestures()
        elif action == "pose":
            # Live posing from the gesture editor: move to one keyframe and hold.
            try:
                frame = clean_frames([{"time": 0.6, "motors": cmd.get("motors") or {}}])
            except ValueError as e:
                self.emit({"type": "error", "message": str(e)})
                return
            self.robot.gesture(frame)
        elif action == "play_frames":
            try:
                frames = clean_frames(cmd.get("frames"))
            except ValueError as e:
                self.emit({"type": "error", "message": str(e)})
                return
            self.robot.gesture(frames)
        elif action == "save_gesture":
            name = str(cmd.get("name", ""))
            if name not in JUNO_GESTURE_DEFS:
                self.emit({"type": "error", "message": f"unknown gesture: {name}"})
                return
            try:
                JUNO_GESTURE_DEFS[name] = clean_frames(cmd.get("frames"))
            except ValueError as e:
                self.emit({"type": "error", "message": str(e)})
                return
            self._register_gestures()
            save_gesture_overrides(self.store.folder)
            self.emit({"type": "gesture_saved", "name": name})
            self.emit_gestures()
        elif action == "reset_gesture":
            name = str(cmd.get("name", ""))
            if name in DEFAULT_GESTURE_DEFS:
                JUNO_GESTURE_DEFS[name] = json.loads(json.dumps(DEFAULT_GESTURE_DEFS[name]))
                self._register_gestures()
                save_gesture_overrides(self.store.folder)
                self.emit_gestures()
        elif action == "test_photo":
            photo = self.robot.take_photo(save=False)
            if photo:
                self.emit({"type": "test_photo", "jpeg_b64": photo})
            else:
                self.emit({"type": "error", "message": "Camera gave no picture."})
        elif action == "ask_face":
            self.ask_face()
        elif action == "reset_streak":
            self.store.streak = 0
            self.store.last_confirmed_day = None
            self.store.save()
            self.emit({"type": "streak", "streak": 0})
        elif action == "stop":
            raise Stopped()

    def drain_commands(self) -> None:
        while True:
            try:
                cmd = self.commands.get_nowait()
            except queue.Empty:
                return
            self.handle_command(cmd)

    def _register_gestures(self) -> None:
        try:
            register_gestures()
        except Exception:
            pass  # tests / no robot libraries

    def emit_gestures(self) -> None:
        self.emit({"type": "gestures", "defs": JUNO_GESTURE_DEFS, "defaults": DEFAULT_GESTURE_DEFS})

    def ask_face(self, boot: bool = False) -> Optional[str]:
        """Feature 4: the child picks Juno's face by saying its name.

        Juno asks with its face visible, then shows the three faces side by
        side while it listens. The operator's face buttons also count.
        """
        self.robot.say(LINES["ask_face_boot" if boot else "ask_face"])
        self._r("picker", True)
        try:
            word, _ = self.wait_for(set(FACES), self.t["choose"] + 5)
        finally:
            self._r("picker", False)
        if word in FACES:
            if word != self.store.config.get("face"):
                self.store.config["face"] = word
                self.store.save()
                self.robot.set_face(word)
            self.emit_config()
            self.robot.say(LINES[f"face_{word}"], "juno_high_five")
            return word
        self.robot.say(LINES["face_none"])
        return None

    def home_flag(self) -> Optional[Path]:
        if self.home_flag_path is not None:
            return self.home_flag_path
        return self.store.folder / "home_activity" if self.store.folder else None

    def set_home(self, on: bool) -> None:
        """Make Juno the robot's power-on activity (read by the daemon)."""
        f = self.home_flag()
        if not f:
            return
        try:
            if on:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("juno\n")
            elif f.exists():
                f.unlink()
        except Exception as e:
            self.emit({"type": "error", "message": f"Could not change the power-on setting: {e}"})

    def emit_mic(self) -> None:
        """Mic status for the website: mode, live level, last words heard."""
        info = self._r("mic_info")
        if isinstance(info, dict):
            self.mic_status = {"type": "mic", **info}
        self.emit(dict(self.mic_status))

    def emit_config(self) -> None:
        c = self.store.config
        f = self.home_flag()
        self.emit({"type": "config", "mode": c.get("mode"), "face": c.get("face"),
                   "demo_timing": bool(c.get("demo_timing")), "child_name": c.get("child_name", ""),
                   "volume": c.get("volume", DEFAULT_CONFIG["volume"]),
                   "home": bool(f and f.exists())})

    def wait_for(self, wanted: set[str], seconds: float, listen: bool = True, sip: bool = False,
                 countdown: Optional[str] = None, yes_after: float = 0.0,
                 done_after: float = 0.0) -> tuple[Optional[str], bool]:
        """Wait until one of ``wanted`` is heard, pressed by the operator, or
        (with ``sip``) the camera sees a sip. Returns (word or "sip" or None,
        came_from_operator). ``countdown`` shows "<text>  0:15" on the screen.
        """
        start = self.clock()
        deadline = start + seconds
        next_mic = start
        self._pending_word = None
        self._pending_from_operator = False
        self._remote_heard.clear()  # words from before this question don't count
        self._r("listening", True)
        try:
            while self.clock() < deadline:
                self.drain_commands()
                if self._force_alert:
                    return None, False
                pw = resolve(self._pending_word, wanted)  # operator buttons: no grace period
                if pw:
                    return pw, self._pending_from_operator
                if sip and self._r("sip_seen"):
                    return "sip", False
                if self.clock() >= next_mic:
                    self.emit_mic()
                    next_mic = self.clock() + MIC_REPORT_S
                left = max(0.0, deadline - self.clock())
                if countdown:
                    self.card(f"{countdown}\n{int(left) // 60}:{int(left) % 60:02d}")
                chunk = min(getattr(self.robot, "listen_chunk", None) or self.listen_chunk, left)
                if chunk <= 0:
                    break
                if listen and self._remote_heard:
                    heard = self._remote_heard.popleft()  # laptop / AirPods mic
                else:
                    heard = self.robot.listen(chunk) if listen else (self.robot.idle(chunk) or "")
                word = classify(heard)
                if heard:
                    self.emit({"type": "heard", "word": word or "", "text": heard[:80]})
                elapsed = self.clock() - start
                word = resolve(word, wanted, yes_means_done=elapsed >= yes_after)
                if word == "done" and elapsed < done_after:
                    word = None  # probably Juno hearing its own "...say done"
                if word:
                    return word, False
            self.drain_commands()
            pw = resolve(self._pending_word, wanted)
            if pw:
                return pw, self._pending_from_operator
            if sip and self._r("sip_seen"):
                return "sip", False
            return None, False
        finally:
            self._r("listening", False)

    # ---- the routine -------------------------------------------------------
    def run_dose(self, dose: str) -> dict:
        self.dose = dose
        self.prompts = 0
        self._force_alert = False
        camera = self.store.config.get("mode") == "photo"

        # 1. Greet
        self.set_state("greet")
        self.card(CARDS["greet"])
        line = LINES["greet_bedtime" if dose == "bedtime" else "greet_morning"]
        self.robot.say(line.format(name=self.name_part()), "juno_hello")

        # 2. Offer a choice. "Later" waits once and offers again; it is not ignoring.
        self.set_state("choose")
        self.card(CARDS["choose"])
        self.robot.say(LINES["choose"], "juno_choose")
        word, _ = self.wait_for({"now", "later", "done"}, self.t["choose"])
        if word == "later":
            self.set_state("later_wait")
            self.card(CARDS["later"])
            self.robot.say(LINES["later_ok"], "juno_wait")
            word, _ = self.wait_for({"now", "done"}, self.t["later"])
            if word != "done":
                self.card(CARDS["offer_again"])
                self.robot.say(LINES["offer_again"])

        confirmed_by: Optional[str] = None
        if word == "done":  # child finished early; accept it
            confirmed_by = "operator" if self._pending_from_operator else "voice"

        if not confirmed_by and not self._force_alert:
            # 3. Juno's turn: mime taking its own medicine, then point to the child's (prompt 1)
            self.set_state("my_turn")
            self.card(CARDS["my_turn"])
            self.robot.say(LINES["my_turn"], "juno_my_turn")
            self.robot.say(LINES["gulp"])
            self.prompts = 1
            self.set_state("wait_confirm")
            self.card(CARDS["your_turn"])
            watching = bool(camera and self._r("start_sip"))
            if camera and not watching:
                self.emit({"type": "error", "message": "Camera check unavailable; using voice instead."})
            self.robot.say(LINES["your_turn_camera" if watching else "your_turn"], "juno_point")

            op = False
            try:
                # 4. Wait for the sip (camera) or "done"/"yes" (voice)
                word, op = self.wait_for({"done"}, self.t["confirm"], sip=watching, countdown="Your turn!",
                                         yes_after=YES_AFTER_S, done_after=DONE_AFTER_S)
                if not word and not self._force_alert:
                    # 5. One silent prompt on the screen (prompt 2). No voice.
                    self.prompts = 2
                    self.set_state("silent_prompt")
                    self.card(None)
                    self.robot.show_text(SILENT_TEXT)
                    word, op = self.wait_for({"done"}, self.t["silent"], sip=watching)
                    self.robot.show_text(None)
            finally:
                if watching:
                    self._r("stop_sip")
            if word == "sip":
                confirmed_by = "camera"
            elif word == "done":
                confirmed_by = "operator" if op else "voice"

        self.card(None)
        if confirmed_by:
            return self._celebrate(dose, confirmed_by)
        return self._alert(dose)

    def _celebrate(self, dose: str, confirmed_by: str) -> dict:
        how = confirmed_by
        photo = None
        if confirmed_by == "camera":
            self.robot.say(LINES["saw_sip"])
        if self.store.config.get("mode") == "photo":
            if confirmed_by != "camera":
                self.robot.say(LINES["photo"])
            photo = self.robot.take_photo()  # uses the sip moment when there was one
            if photo:
                self.emit({"type": "photo", "jpeg_b64": photo})
        entry, increased = self.store.record(dose, True, how, self.prompts, self.today(), self.now())
        if photo:
            entry["photo"] = True
            self.store.save()
        self.set_state("celebrate")
        n = self.store.streak
        self.card(None)
        # Confetti screen: "You did it, Maya!", streak stars, and the child's photo in camera mode.
        self._r("celebrate", (self.store.config.get("child_name") or "").strip(), n, bool(photo))
        line = LINES["celebrate_same_day"] if not increased else (
            LINES["celebrate_1"] if n == 1 else LINES["celebrate_n"])
        self.robot.say(line.format(name=self.name_part(), n=n), "juno_high_five")
        self.emit({"type": "streak", "streak": n})
        self.emit({"type": "log", **entry})
        self.emit(self.store.supply_summary(self.today()))
        self.set_state("done")
        return entry

    def _alert(self, dose: str) -> dict:
        self.set_state("alerted")
        entry, _ = self.store.record(dose, False, self.store.config.get("mode", "voice"), self.prompts, self.today(), self.now())
        when = "Bedtime" if dose == "bedtime" else "Morning"
        self.emit({"type": "alert", "time": entry["time"],
                   "message": f"{when} dose not confirmed after two calm prompts. Juno has gone quiet."})
        self.emit({"type": "streak", "streak": self.store.streak})
        self.emit({"type": "log", **entry})
        self.emit(self.store.supply_summary(self.today()))
        self.set_state("done")
        return entry

    def due_dose(self, now: Optional[dt.datetime] = None) -> Optional[str]:
        """A scheduled dose whose time has come and hasn't run today."""
        if not self.store.config.get("auto_schedule"):
            return None
        now = now or self.now()
        for dose, hhmm in self.store.config.get("dose_times", {}).items():
            try:
                h, m = (int(x) for x in str(hhmm).split(":"))
            except ValueError:
                continue
            start = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if start <= now < start + dt.timedelta(minutes=60) and self.store.done_today.get(dose) != now.date().isoformat():
                return dose
        return None

    def run_forever(self, max_doses: Optional[int] = None, greet: bool = False) -> None:
        self.set_state("greet")  # running from the first moment: the console must never offer "Start Juno"
        saved = {k: self.store.config.get(c) for k, c in
                 (("gain", "mic_gain"), ("min_conf", "mic_min_conf"), ("highpass", "mic_highpass"))}
        if any(v is not None for v in saved.values()):
            self._r("mic_command", "mic_set", saved)
        if greet:
            self.robot.say(LINES["boot"].format(name=self.name_part()), "juno_hello")
            if self.store.config.get("ask_face_on_boot", True):
                self.set_state("choose_face")
                self.ask_face(boot=True)
        self.emit(dict(self.mic_status))
        self.emit({"type": "ready"})
        self.emit_config()
        self.emit_gestures()
        self.emit({"type": "streak", "streak": self.store.streak})
        self.emit(self.store.supply_summary(self.today()))
        self.set_state("waiting_window")
        doses = 0
        while not self.stopped:
            if max_doses is not None and doses >= max_doses:
                self.drain_commands()  # tests: answer anything queued, then stop
                return
            self.drain_commands()
            dose = self._start_requested or self.due_dose()
            if dose:
                self._start_requested = None
                self.run_dose(dose)
                doses += 1
                if max_doses is not None and doses >= max_doses:
                    return
                self.set_state("waiting_window")
            else:
                self.robot.idle(0.5)


# --------------------------------------------------------------------------
# Plumbing: events out, commands in
# --------------------------------------------------------------------------

_print_lock = threading.Lock()

# Live Mic updates that are fine to lose when the Bluetooth link is busy.
LIVE_EVENT_TYPES = {"mic_level", "hear"}
LIVE_KINDS_KEPT = {"final", "instant", "said", "ignored", "remote"}  # "hear" kinds that must not be lost


def _write_line(event: dict) -> None:
    line = EVENT_PREFIX + json.dumps(event, separators=(",", ":"))
    with _print_lock:  # never interleave two lines
        print(line, flush=True)


class EventWriter:
    """Sends events to the daemon from one background thread.

    Why: the daemon forwards each line over Bluetooth before reading the next.
    If Bluetooth is slower than Juno's output, the pipe fills and print()
    blocks. In the mic thread that meant missed audio ("dropped audio 118
    times"), and in the main thread Juno itself would freeze. Now nobody but
    this thread waits, and live mic updates are dropped (oldest first) when
    the link falls behind. Routine events (state, log, alert...) are never dropped.
    """

    LIVE_MAX = 12  # about 3 s of live updates; older ones are thrown away

    def __init__(self, write: Callable[[dict], None] = _write_line):
        self.write = write
        self.important: "collections.deque[dict]" = collections.deque()
        self.live: "collections.deque[dict]" = collections.deque(maxlen=self.LIVE_MAX)
        self.dropped = 0
        self._wake = threading.Event()
        self._lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True, name="juno-events").start()

    @staticmethod
    def droppable(event: dict) -> bool:
        if event.get("type") not in LIVE_EVENT_TYPES:
            return False
        return not (event.get("type") == "hear" and event.get("kind") in LIVE_KINDS_KEPT)

    def __call__(self, event: dict) -> None:
        with self._lock:
            if self.droppable(event):
                if len(self.live) == self.live.maxlen:
                    self.dropped += 1
                self.live.append(event)
            else:
                self.important.append(event)
        self._wake.set()

    def _next(self) -> Optional[dict]:
        with self._lock:
            if self.important:
                return self.important.popleft()
            if self.live:
                return self.live.popleft()
            self._wake.clear()
            return None

    def _run(self) -> None:
        while True:
            event = self._next()
            if event is None:
                self._wake.wait(0.5)
                continue
            try:
                self.write(event)
            except Exception:
                pass

    def flush(self, timeout: float = 2.0) -> None:
        """Wait (briefly) until everything queued has been written."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                if not self.important and not self.live:
                    return
            time.sleep(0.02)


def print_event(event: dict) -> None:
    _write_line(event)


def start_control_listener(commands: "queue.Queue[dict]", port: int = CONTROL_PORT) -> threading.Thread:
    def loop() -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        while True:
            data, _ = sock.recvfrom(65535)
            try:
                msg = json.loads(data.decode("utf-8"))
                if isinstance(msg, dict):
                    msg["_rx"] = time.monotonic()  # arrival time (to ignore laptop-mic echo of Juno's voice)
                    commands.put(msg)
            except Exception:
                pass

    th = threading.Thread(target=loop, daemon=True, name="juno-control")
    th.start()
    return th


# --------------------------------------------------------------------------
# Real robot adapter
# --------------------------------------------------------------------------

class GigiAdapter:
    """Connects JunoBrain to Gigi. Everything runs on the main thread (OpenCV needs it)."""

    def __init__(self, face: str, emit: Optional[Callable[[dict], None]] = None):
        from gigi.core.robot import Character  # heavy import, robot only
        from gigi.core.config import ASSETS_DIR
        from gigi.activities.juno.common import faces

        register_gestures()
        written = faces.ensure_faces(Path(ASSETS_DIR) / "face")  # first start only
        if written:
            print(f"[Juno] Drew {len(written)} face frames.", flush=True)
        faces.register_characters()
        face = face if face in FACES else "pup"
        self.face_animal = face
        self._picker_img = None
        self._last_photo_frame = None
        self.idle_eyes_on = True
        self.eyes_while_listening = True  # switched off automatically if it costs audio
        self._eye_drops: list = []
        self._eyes = None
        self._eyes_last = None
        self.gigi = Character(character_name=f"juno_{face}", activity="juno")
        self.gigi.show_camera_feed = False
        # Privacy (design plan 3.7): Juno only needs presence, never identity.
        self.gigi.disable_face_tracking = True
        self.sip_watcher = None
        self._sip_frame = None

        # Always-on keyword listener (falls back to Gigi's listening if unavailable).
        from gigi.core.config import RESOURCES_DIR
        from gigi.activities.juno.common.listener import KeywordListener
        mic = getattr(getattr(self.gigi, "hearing", None), "mic_index", None)
        self.emit = emit or (lambda event: None)
        self.live_until = 0.0  # website's Live Mic tab is open until then
        self._speech = (0.0, 0.0)  # (start, end) of Juno's last line, end grows while talking
        self.listener = KeywordListener(str(RESOURCES_DIR), mic_index=mic, verbose=True,  # words go to the robot log
                                        on_event=self.emit)
        self._last_restart = 0.0
        if self.listener.start():
            self.listen_mode, self.listen_chunk = "keywords", 1.0
            self.listen_detail = "Always-on keyword listening (Vosk)"
        else:
            self.listen_mode, self.listen_chunk = "fallback", LISTEN_CHUNK
            self.listen_detail = f"Using Gigi's normal listening ({self.listener.error})"
            if "not available" in (self.listener.error or "") or "no Vosk" in (self.listener.error or ""):
                self.listener = None  # can never work on this robot
        print(f"[Juno] Microphone: {self.listen_detail}", flush=True)

    def use_volume(self, get_pct) -> None:
        """Boost Gigi's speech in software; reads the setting before every sentence."""
        try:
            from gigi.activities.juno.common.volume import install
            ok = install(getattr(self.gigi, "speech", None), get_pct)
            print(f"[Juno] Volume boost {'on' if ok else 'not available'} ({get_pct()}%)", flush=True)
        except Exception as e:
            print(f"[Juno] Volume boost not available ({e})", flush=True)

    def say(self, text: str, gesture: Optional[str] = None) -> None:
        print(f"[Juno] say: {text} ({gesture or 'no gesture'})", flush=True)
        if time.monotonic() < self.live_until:
            self.emit({"type": "hear", "src": "juno", "kind": "said", "text": text})
        self._speech = (time.monotonic(), float("inf"))
        if self.listener:
            self.listener.mute(True)  # never hear itself
        self._eyes_last = None  # eyes start fresh (open, centred) after each sentence
        try:
            self.gigi.run_character(viseme_data={"text": text, "file": None}, movement_data=gesture)
        finally:
            self._speech = (self._speech[0], time.monotonic() + MUTE_TAIL_S)
            if self.listener:
                self.listener.mute(False)
                self.listener.clear()

    def was_speaking(self, at: Optional[float]) -> bool:
        """True if a laptop-mic phrase arrived while Juno was talking (its own echo)."""
        start, end = self._speech
        return start <= (at if at is not None else time.monotonic()) <= end

    def mic_command(self, action: str, cmd: dict) -> Optional[dict]:
        """Live Mic tab: transcript on/off, gain, confidence, recordings, ALSA volume."""
        L = self.listener
        if action == "transcript":
            on = bool(cmd.get("on", True))
            self.live_until = time.monotonic() + LIVE_KEEPALIVE_S if on else 0.0
            if L:
                L.set_live(on)
                if cmd.get("all_words") is not None:
                    L.all_words = bool(cmd["all_words"])
                self._keywords_ok()  # restarts the listener if it stopped
            return None
        if not L or not L.running:
            return {"type": "error", "message": "The robot's always-on mic isn't running, so this mic tool can't be used. "
                                                "See the Live Mic tab for the reason."}
        if action == "mic_set":
            L.set_options(gain=cmd.get("gain"), min_conf=cmd.get("min_conf"), highpass=cmd.get("highpass"))
        elif action == "mic_record":
            L.request_clip(float(cmd.get("seconds") or 3))
        elif action == "mic_hw":
            pct = cmd.get("percent")
            return {"type": "mic_hw", **L.alsa_capture(int(pct) if pct is not None else None)}
        return None

    def gesture(self, name_or_frames) -> None:
        """Play a gesture by name, or a list of keyframes from the editor."""
        self.gigi.run_character(movement_data=name_or_frames)

    def set_face(self, face: str) -> None:
        """Swap the face while running (reload the sprite set in place)."""
        f = getattr(self.gigi, "face", None)
        if not f or face not in FACES:
            return
        try:
            from gigi.expression.face_definitions import CHARACTERS
            f.character = CHARACTERS[f"juno_{face}"]
            f.initialize_character(save=True)
            self.face_animal = face
            f.display_image_file(None)  # redraw now with the new face
            self._eyes_last = None
            self.gigi._cv_wait(0.2)
        except Exception as e:
            print(f"[Juno] Face swap failed ({e}); it will apply on next start.", flush=True)

    def _keywords_ok(self) -> bool:
        """True when the always-on listener is running; restarts it if it stopped."""
        L = self.listener
        if not L:
            return False
        if not L.running and time.monotonic() - self._last_restart > 10:
            self._last_restart = time.monotonic()
            if L.ensure_running():
                print("[Juno] Microphone listener restarted.", flush=True)
            else:
                print(f"[Juno] Microphone listener still down: {L.error}", flush=True)
        if L.running:
            self.listen_mode, self.listen_chunk = "keywords", 1.0
            self.listen_detail = "Always-on keyword listening (Vosk)"
        else:
            self.listen_mode, self.listen_chunk = "fallback", LISTEN_CHUNK
            self.listen_detail = f"Using Gigi's normal listening ({L.error})"
        return L.running

    def mic_info(self) -> dict:
        L = self.listener
        ok = self._keywords_ok()
        return {"mode": "keywords" if ok else "fallback", "detail": self.listen_detail,
                "level": round(float(L.level), 3) if L else None,
                "last": (L.last_text if L else ""), "missing": (L.missing_words if L else []),
                "device": (L.device_name if L else ""), "rate": (L.rate if L else 0),
                "gain": (L.gain if L else None), "min_conf": (L.min_conf if L else None),
                "highpass": (L.highpass if L else None), "overflows": (L.overflows if L else 0),
                "all_words": (L.all_words if L else False), "notice": (L.notice if L else ""),
                "error": (L.error or "") if L else self.listen_detail}

    def listen(self, seconds: float) -> str:
        if self._keywords_ok():
            # Keep the face animating while we wait for a word, unless drawing it
            # makes the robot fall behind on audio (then the eyes rest while listening).
            end = time.monotonic() + seconds
            L = self.listener
            seen = L.overflows
            while time.monotonic() < end:
                phrase = L.get(min(0.04, max(0.0, end - time.monotonic())))
                if phrase:
                    return phrase
                if self.eyes_while_listening:
                    self._check_eye_cost(L.overflows - seen)
                    self._eyes_tick()
                seen = L.overflows
                self.gigi._cv_wait(0.01)
            return ""
        h = getattr(self.gigi, "hearing", None)
        if not h:
            time.sleep(seconds)
            return ""
        h.texts = []
        self.gigi.listen_backchannel(timeout=seconds, show_camera_feed=False)
        return " ".join(h.texts).strip()

    # ---- screen overlays (the face stays visible underneath) ----
    def _refresh(self) -> None:
        f = getattr(self.gigi, "face", None)
        img = getattr(f, "last_face_image", None) if f else None
        if img is not None:
            try:
                f.display_face(img)
            except Exception:
                pass

    def card(self, text: Optional[str]) -> None:
        f = getattr(self.gigi, "face", None)
        if f is not None:
            f.overlay_text = text or None
            self._refresh()

    def listening(self, on: bool) -> None:
        f = getattr(self.gigi, "face", None)
        if f is not None:
            f.feedback_state = "listening" if on else None
            self._refresh()

    # ---- full-screen moments: face picker and celebration ----
    def _show_image(self, img) -> None:
        f = self.gigi.face
        f.show_face = False  # pause blinking/talking animation while our picture is up
        f.display_face(img)
        self.gigi._cv_wait(0.01)

    def _restore_face(self) -> None:
        f = self.gigi.face
        f.overlay_text = None
        f.display_image_file(None)  # back to the animated face
        self._eyes_last = None
        self.gigi._cv_wait(0.01)

    def picker(self, on: bool) -> None:
        try:
            if on:
                if self._picker_img is None:
                    from gigi.activities.juno.common import celebrate, faces
                    self._picker_img = celebrate.picker_image(faces)
                self._show_image(self._picker_img)
            else:
                self._restore_face()
        except Exception as e:
            print(f"[Juno] Face picker screen failed: {e}", flush=True)

    def celebrate(self, name: str, streak: int, with_photo: bool) -> None:
        try:
            from gigi.activities.juno.common import celebrate, faces
            photo = self._last_photo_frame if with_photo else None
            smile = None if photo is not None else faces.draw_frame(self.face_animal, 9)
            c = celebrate.Celebration(name=name, streak=streak, photo_bgr=photo, smile_rgb=smile)
            for i in range(c.n_frames):
                self._show_image(c.frame(i))
                self.gigi._cv_wait(1.0 / c.fps)
            self.gigi._cv_wait(0.6)  # hold the final card a moment
        except Exception as e:
            print(f"[Juno] Celebration screen failed: {e}", flush=True)
        finally:
            self._last_photo_frame = None
            self._restore_face()

    # ---- sip check (camera mode only) ----
    def _start_camera(self) -> bool:
        v = getattr(self.gigi, "vision", None)
        if not v:
            return False
        flags = getattr(v, "processing_flags", None)
        if isinstance(flags, dict):
            # Raw frames only: no face recognition, emotion or gesture models.
            self._saved_flags = dict(flags)
            for k in list(flags):
                flags[k] = False
        if not v.running:
            v.run_vision(show_window=False)
        return True

    def _stop_camera(self) -> None:
        v = getattr(self.gigi, "vision", None)
        if not v:
            return
        try:
            if v.running:
                v.stop_vision()
        finally:
            if isinstance(getattr(v, "processing_flags", None), dict) and getattr(self, "_saved_flags", None):
                v.processing_flags.update(self._saved_flags)

    def _latest_frame(self):
        v = getattr(self.gigi, "vision", None)
        if not v:
            return None
        with v.frame_lock:
            raw = getattr(v, "raw_frame", None)
            return raw.copy() if raw is not None else None

    def start_sip(self) -> bool:
        from gigi.activities.juno.common.sip import SipWatcher
        self._sip_frame = None
        if not self._start_camera():
            return False
        w = SipWatcher(self._latest_frame)
        if not w.start():
            print(f"[Juno] {w.error}", flush=True)
            self._stop_camera()
            return False
        self.sip_watcher = w
        return True

    def sip_seen(self) -> bool:
        w = self.sip_watcher
        return bool(w and w.seen)

    def stop_sip(self) -> None:
        w, self.sip_watcher = self.sip_watcher, None
        if w:
            w.stop()
            self._sip_frame = w.best_frame
            print(f"[Juno] Sip check: {w.frames} frames, seen={w.seen}"
                  + (f", error={w.error}" if w.error else ""), flush=True)
        self._stop_camera()

    def show_text(self, text: Optional[str]) -> None:
        face = getattr(self.gigi, "face", None)
        if face:
            face.display_text(text or None)

    def take_photo(self, save: bool = True) -> Optional[str]:
        v = getattr(self.gigi, "vision", None)
        if not v:
            return None
        import cv2  # robot only
        started = False
        try:
            frame = self._sip_frame
            self._sip_frame = None
            if frame is None and not v.running:
                self._start_camera()
                started = True
            end = time.time() + 4.0
            while time.time() < end and frame is None:
                frame = self._latest_frame()
                if frame is None:
                    time.sleep(0.1)
            if frame is None:
                return None
            self._last_photo_frame = frame.copy()  # shown on the celebration screen
            h, w = frame.shape[:2]
            frame = cv2.resize(frame, (320, int(320 * h / w)))
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 60])
            if not ok:
                return None
            if not save:  # test photo for aiming the camera: never stored
                return base64.b64encode(buf.tobytes()).decode("ascii")
            # Saved only because the family chose photo mode, and only from the dose window.
            from gigi.core.config import DATA_DIR
            folder = Path(DATA_DIR) / "juno" / "photos"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{dt.datetime.now():%Y%m%d_%H%M%S}.jpg").write_bytes(buf.tobytes())
            return base64.b64encode(buf.tobytes()).decode("ascii")
        except Exception as e:
            print(f"[Juno] Photo failed: {e}", flush=True)
            return None
        finally:
            if started:
                self._stop_camera()

    def idle(self, seconds: float) -> str:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._eyes_tick()
            self.gigi._cv_wait(min(0.04, max(0.0, end - time.monotonic())))
        return ""

    def _check_eye_cost(self, new_drops: int) -> None:
        """Turn off eye animation during listening if it keeps costing audio."""
        now = time.monotonic()
        if new_drops <= 0:
            return
        self._eye_drops = [t for t in self._eye_drops if now - t < EYE_DROP_WINDOW_S] + [now] * new_drops
        if len(self._eye_drops) >= EYE_DROP_LIMIT:
            self.eyes_while_listening = False
            msg = ("Paused the blinking eyes while Juno listens: the robot was dropping audio. "
                   "They still blink between questions.")
            print(f"[Juno] {msg}", flush=True)
            if self.listener:
                self.listener.notice = msg
            self.emit({"type": "mic_notice", "message": msg})

    # ---- lifelike eyes while waiting (blinks + glances) ----
    def _eyes_tick(self) -> None:
        """Show the right eye frame for this moment. Cheap when nothing changes."""
        f = getattr(self.gigi, "face", None)
        if f is None or not getattr(f, "show_face", True) or not self.idle_eyes_on:
            self._eyes_last = None
            return
        now = time.monotonic()
        if self._eyes is None or self._eyes_last is None:
            from gigi.activities.juno.common.idle import IdleEyes
            self._eyes = IdleEyes(now)
        expr, i = self._eyes.frame(now)
        try:
            frames = f.character["images"]["Eyes"].get(expr) or {}
            keys = sorted(frames, key=lambda k: int(k) if str(k).isdigit() else 0)
            if not keys:
                expr, keys = "idle", ["1"]
            want = (expr, keys[min(i, len(keys) - 1)])
            if want == self._eyes_last:
                return
            img = f.set_face({"Eyes": want, "Mouth": ("idle", "1"), "Nose": ("idle", "1")})
            if img is not None:
                f.display_face(img)
            self._eyes_last = want
        except Exception as e:  # never let decoration break the routine
            print(f"[Juno] Idle eyes off ({e})", flush=True)
            self.idle_eyes_on = False

    def close(self) -> None:
        g = self.gigi
        try:
            if self.listener:
                self.listener.stop()
            if self.sip_watcher:
                self.sip_watcher.stop()
            if getattr(g, "movement", None):
                g.movement.release()
            if getattr(g, "vision", None) and g.vision.running:
                g.vision.stop_vision()
            if getattr(g, "face", None):
                g.face.stop_face()
            g.stop_character()
        except Exception as e:
            print(f"[Juno] Cleanup warning: {e}", flush=True)


def main() -> None:
    from gigi.core.config import DATA_DIR

    def on_term(signum, frame):  # daemon "stop" sends SIGTERM
        raise Stopped()

    signal.signal(signal.SIGTERM, on_term)

    store = JunoStore(Path(DATA_DIR) / "juno")
    load_gesture_overrides(store.folder)
    commands: "queue.Queue[dict]" = queue.Queue()
    start_control_listener(commands)
    events = EventWriter()
    robot = GigiAdapter(store.config.get("face", "pup"), emit=events)
    robot.use_volume(lambda: store.config.get("volume", DEFAULT_CONFIG["volume"]))
    brain = JunoBrain(robot, store, events, commands)
    from gigi.core.config import PROJECT_ROOT
    brain.home_flag_path = Path(PROJECT_ROOT) / ".juno_home"  # same file the daemon checks
    greet = "--no-greeting" not in sys.argv[1:]
    try:
        brain.run_forever(greet=greet)
    except (Stopped, KeyboardInterrupt):
        print("[Juno] Stopping.", flush=True)
    finally:
        events({"type": "state", "state": "stopped"})
        events.flush()
        robot.close()


if __name__ == "__main__":
    main()
