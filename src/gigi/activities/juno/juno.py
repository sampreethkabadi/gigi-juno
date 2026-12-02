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
LISTEN_CHUNK = 5.0  # seconds per listening window; operator input is checked between windows

DEFAULT_CONFIG: dict[str, Any] = {
    "mode": "voice",  # "voice" | "photo"
    "face": "pup",  # "pup" | "cat" | "bear"
    "demo_timing": True,
    "dose_times": {"morning": "08:00", "bedtime": "20:00"},
    "auto_schedule": False,  # demo: start doses from the console only
    "child_name": "",
}

FACES = ("pup", "cat", "bear")  # drawn by common/faces.py as juno_pup / juno_cat / juno_bear

LINES = {
    "greet_morning": "Good morning! It's medicine time.",
    "greet_bedtime": "Good evening! It's medicine time.",
    "choose": "Do you want to take it now, or after your last bite?",
    "later_ok": "Okay. I'll wait.",
    "offer_again": "Ready now?",
    "my_turn": "My turn first.",
    "your_turn": "Your turn! Say done when you're finished.",
    "celebrate_1": "High five! That's one day in a row.",
    "celebrate_n": "High five! That's {n} days in a row.",
    "celebrate_same_day": "High five! Great job.",
    "photo": "Hold still for one picture.",
    "ask_face": "Which face do you want today? Pup, cat, or bear?",
    "face_pup": "Woof! I'm a pup now.",
    "face_cat": "Meow! I'm a cat now.",
    "face_bear": "Hi! I'm a bear now.",
    "face_none": "Okay, I'll keep this face.",
}

SILENT_TEXT = "Medicine time\n\nSay \"done\" when\nyou're finished"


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
    """Map a transcript to one of: done, later, now, pup, cat, bear (or None)."""
    t = (text or "").lower()
    words = set(re.findall(r"[a-z']+", t))
    if not words:
        return None
    if words & {"done", "finished", "finish", "did"} or "all done" in t:
        return "done"
    if "not now" in t or words & {"later", "wait", "after"}:
        return "later"
    if words & {"now", "ready", "yes", "yeah", "okay", "ok", "sure"}:
        return "now"
    for face in ("pup", "cat", "bear"):
        if face in words or (face == "pup" and "puppy" in words):
            return face
    return None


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
        entry = {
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
        self._start_requested: Optional[str] = None
        self._force_alert = False
        self.stopped = False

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
            if word in ("yes",):
                word = "now"
            if word in ("done", "now", "later", "no") or word in FACES:
                self._pending_word = "later" if word == "no" else word
                self._pending_from_operator = True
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
            if cmd.get("face") in FACES and cmd["face"] != self.store.config.get("face"):
                self.store.config["face"] = cmd["face"]
                self.robot.set_face(cmd["face"])
                changed = True
            if isinstance(cmd.get("demo_timing"), bool):
                self.store.config["demo_timing"] = cmd["demo_timing"]
                changed = True
            if changed:
                self.store.save()
                self.emit_config()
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

    def ask_face(self) -> None:
        """Feature 4: the child picks Juno's face by saying its name."""
        self.robot.say(LINES["ask_face"])
        word, _ = self.wait_for(set(FACES), self.t["choose"])
        if word in FACES:
            self.store.config["face"] = word
            self.store.save()
            self.robot.set_face(word)
            self.emit_config()
            self.robot.say(LINES[f"face_{word}"], "juno_high_five")
        else:
            self.robot.say(LINES["face_none"])

    def emit_config(self) -> None:
        c = self.store.config
        self.emit({"type": "config", "mode": c.get("mode"), "face": c.get("face"),
                   "demo_timing": bool(c.get("demo_timing"))})

    def wait_for(self, wanted: set[str], seconds: float, listen: bool = True) -> tuple[Optional[str], bool]:
        """Listen until one of ``wanted`` is heard (or pressed by the operator).

        Returns (word or None, came_from_operator).
        """
        deadline = self.clock() + seconds
        self._pending_word = None
        self._pending_from_operator = False
        while self.clock() < deadline:
            self.drain_commands()
            if self._force_alert:
                return None, False
            if self._pending_word in wanted:
                return self._pending_word, self._pending_from_operator
            chunk = min(self.listen_chunk, max(0.0, deadline - self.clock()))
            if chunk <= 0:
                break
            heard = self.robot.listen(chunk) if listen else (self.robot.idle(chunk) or "")
            word = classify(heard)
            if heard:
                self.emit({"type": "heard", "word": word or "", "text": heard[:80]})
            if word in wanted:
                return word, False
        self.drain_commands()
        if self._pending_word in wanted:
            return self._pending_word, self._pending_from_operator
        return None, False

    # ---- the routine -------------------------------------------------------
    def run_dose(self, dose: str) -> dict:
        self.dose = dose
        self.prompts = 0
        self._force_alert = False

        # 1. Greet
        self.set_state("greet")
        self.robot.say(LINES["greet_bedtime" if dose == "bedtime" else "greet_morning"], "juno_hello")

        # 2. Offer a choice. "Later" waits once and offers again; it is not ignoring.
        self.set_state("choose")
        self.robot.say(LINES["choose"], "juno_choose")
        word, _ = self.wait_for({"now", "later", "done"}, self.t["choose"])
        if word == "later":
            self.set_state("later_wait")
            self.robot.say(LINES["later_ok"], "juno_wait")
            word, _ = self.wait_for({"now", "done"}, self.t["later"], listen=True)
            if word != "done":
                self.robot.say(LINES["offer_again"])

        confirmed_by: Optional[str] = None
        if word == "done":  # child finished early; accept it
            confirmed_by = "operator" if self._pending_from_operator else "voice"

        if not confirmed_by and not self._force_alert:
            # 3. Juno's turn, then point to the medicine (prompt 1)
            self.set_state("my_turn")
            self.robot.say(LINES["my_turn"], "juno_my_turn")
            self.prompts = 1
            self.set_state("wait_confirm")
            self.robot.say(LINES["your_turn"], "juno_point")
            self.robot.gesture("juno_wait")

            # 4. Wait for "done"
            word, op = self.wait_for({"done"}, self.t["confirm"])
            if word == "done":
                confirmed_by = "operator" if op else "voice"
            elif not self._force_alert:
                # 5. One silent prompt on the screen (prompt 2). No voice.
                self.prompts = 2
                self.set_state("silent_prompt")
                self.robot.show_text(SILENT_TEXT)
                word, op = self.wait_for({"done"}, self.t["silent"])
                self.robot.show_text(None)
                if word == "done":
                    confirmed_by = "operator" if op else "voice"

        if confirmed_by:
            return self._celebrate(dose, confirmed_by)
        return self._alert(dose)

    def _celebrate(self, dose: str, confirmed_by: str) -> dict:
        how = confirmed_by
        if self.store.config.get("mode") == "photo":
            self.robot.say(LINES["photo"])
            photo = self.robot.take_photo()
            if photo:
                self.emit({"type": "photo", "jpeg_b64": photo})
                how = "photo"
        entry, increased = self.store.record(dose, True, how, self.prompts, self.today(), self.now())
        self.set_state("celebrate")
        n = self.store.streak
        line = LINES["celebrate_same_day"] if not increased else (
            LINES["celebrate_1"] if n == 1 else LINES["celebrate_n"].format(n=n))
        self.robot.say(line, "juno_high_five")
        self.emit({"type": "streak", "streak": n})
        self.emit({"type": "log", **entry})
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

    def run_forever(self, max_doses: Optional[int] = None) -> None:
        self.emit({"type": "ready"})
        self.emit_config()
        self.emit_gestures()
        self.emit({"type": "streak", "streak": self.store.streak})
        self.set_state("waiting_window")
        doses = 0
        while not self.stopped:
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

def print_event(event: dict) -> None:
    print(EVENT_PREFIX + json.dumps(event), flush=True)


def start_control_listener(commands: "queue.Queue[dict]", port: int = CONTROL_PORT) -> threading.Thread:
    def loop() -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        while True:
            data, _ = sock.recvfrom(65535)
            try:
                msg = json.loads(data.decode("utf-8"))
                if isinstance(msg, dict):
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

    def __init__(self, face: str):
        from gigi.core.robot import Character  # heavy import, robot only
        from gigi.core.config import ASSETS_DIR
        from gigi.activities.juno.common import faces

        register_gestures()
        written = faces.ensure_faces(Path(ASSETS_DIR) / "face")  # first start only
        if written:
            print(f"[Juno] Drew {len(written)} face frames.", flush=True)
        faces.register_characters()
        face = face if face in FACES else "pup"
        self.gigi = Character(character_name=f"juno_{face}", activity="juno")
        self.gigi.show_camera_feed = False
        # Privacy (design plan 3.7): Juno only needs presence, never identity.
        self.gigi.disable_face_tracking = True

    def say(self, text: str, gesture: Optional[str] = None) -> None:
        print(f"[Juno] say: {text} ({gesture or 'no gesture'})", flush=True)
        self.gigi.run_character(viseme_data={"text": text, "file": None}, movement_data=gesture)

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
            self.gigi._cv_wait(0.2)
        except Exception as e:
            print(f"[Juno] Face swap failed ({e}); it will apply on next start.", flush=True)

    def listen(self, seconds: float) -> str:
        h = getattr(self.gigi, "hearing", None)
        if not h:
            time.sleep(seconds)
            return ""
        h.texts = []
        self.gigi.listen_backchannel(timeout=seconds, show_camera_feed=False)
        return " ".join(h.texts).strip()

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
            if not v.running:
                v.run_vision(show_window=False)
                started = True
            frame = None
            end = time.time() + 4.0
            while time.time() < end and frame is None:
                with v.frame_lock:
                    raw = getattr(v, "raw_frame", None)
                    frame = raw.copy() if raw is not None else None
                if frame is None:
                    time.sleep(0.1)
            if frame is None:
                return None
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
                v.stop_vision()

    def idle(self, seconds: float) -> str:
        self.gigi._cv_wait(seconds)
        return ""

    def close(self) -> None:
        g = self.gigi
        try:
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
    robot = GigiAdapter(store.config.get("face", "pup"))
    brain = JunoBrain(robot, store, print_event, commands)
    try:
        brain.run_forever()
    except (Stopped, KeyboardInterrupt):
        print("[Juno] Stopping.", flush=True)
    finally:
        print_event({"type": "state", "state": "stopped"})
        robot.close()


if __name__ == "__main__":
    main()
