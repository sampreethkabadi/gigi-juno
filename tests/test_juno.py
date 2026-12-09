"""Tests for the Juno routine (I440/540 Group 7), run without robot hardware.

    python -m unittest tests/test_juno.py -v
"""

import datetime as dt
import importlib.util
import json
import queue
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("juno", ROOT / "src/gigi/activities/juno/juno.py")
juno = importlib.util.module_from_spec(_spec)
sys.modules["juno"] = juno
_spec.loader.exec_module(juno)

# gesture_definitions has no heavy imports; load it directly as well
_gspec = importlib.util.spec_from_file_location("gd", ROOT / "src/gigi/expression/gesture_definitions.py")
gd = importlib.util.module_from_spec(_gspec)
_gspec.loader.exec_module(gd)
juno.register_gestures(gd.BASIC_GESTURES)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class FakeRobot:
    """Plays a script: each listen() returns the next utterance (or '' when none)."""

    def __init__(self, clock, utterances=(), on_listen=None):
        self.clock = clock
        self.utterances = list(utterances)
        self.on_listen = on_listen
        self.said, self.gestures, self.screen = [], [], []
        self.listens = 0
        self.photos = 0

    def say(self, text, gesture=None):
        self.said.append(text)
        if gesture:
            self.gestures.append(gesture)

    def gesture(self, name):
        self.gestures.append(name)

    def listen(self, seconds):
        self.listens += 1
        if self.on_listen:
            self.on_listen(self.listens)
        self.clock.now += seconds
        return self.utterances.pop(0) if self.utterances else ""

    def show_text(self, text):
        self.screen.append(text)

    def take_photo(self, save=True):
        self.photos += 1
        self.saved_photos = getattr(self, "saved_photos", 0) + (1 if save else 0)
        return "ZmFrZQ=="

    def set_face(self, face):
        self.faces = getattr(self, "faces", []) + [face]

    def idle(self, seconds):
        self.clock.now += seconds
        return ""


def make(utterances=(), config=None, on_listen=None, today=dt.date(2026, 12, 8), store_dir=None):
    clock = FakeClock()
    robot = FakeRobot(clock, utterances, on_listen)
    store = juno.JunoStore(Path(store_dir) if store_dir else None)
    if config:
        store.config.update(config)
    events = []
    commands = queue.Queue()
    brain = juno.JunoBrain(robot, store, events.append, commands, clock=clock, today=lambda: today)
    return brain, robot, store, events, commands


def states(events):
    return [e["state"] for e in events if e["type"] == "state"]


class TestClassify(unittest.TestCase):
    def test_words(self):
        c = juno.classify
        self.assertEqual(c("I'm done"), "done")
        self.assertEqual(c("all done!"), "done")
        self.assertEqual(c("finished"), "done")
        self.assertEqual(c("later please"), "later")
        self.assertEqual(c("not now"), "later")
        self.assertEqual(c("now"), "now")
        self.assertEqual(c("okay"), "yes")
        self.assertEqual(c("yeah"), "yes")
        self.assertEqual(c("ready"), "now")
        self.assertEqual(c("I took it"), "done")
        self.assertEqual(c("no"), "later")
        self.assertEqual(c("puppy"), "pup")
        self.assertIsNone(c(""))
        self.assertIsNone(c("banana"))
        self.assertIsNone(c("I don't know"))  # "don't" must not read as "done"


class TestRoutine(unittest.TestCase):
    def test_cooperative_child(self):
        brain, robot, store, events, _ = make(["now", "done"])
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "confirmed")
        self.assertEqual(entry["mode"], "voice")
        self.assertEqual(entry["prompts"], 1)
        self.assertEqual(states(events), ["greet", "choose", "my_turn", "wait_confirm", "celebrate", "done"])
        self.assertEqual(robot.gestures[:4], ["juno_hello", "juno_choose", "juno_my_turn", "juno_point"])
        self.assertIn("juno_high_five", robot.gestures)
        self.assertEqual(store.streak, 1)
        self.assertEqual([e["type"] for e in events if e["type"] in ("log", "alert")], ["log"])

    def test_ignoring_child_gets_two_prompts_then_private_alert(self):
        brain, robot, store, events, _ = make([])
        entry = brain.run_dose("bedtime")
        self.assertEqual(entry["result"], "not_confirmed")
        self.assertEqual(entry["prompts"], 2)
        self.assertIn("silent_prompt", states(events))
        self.assertEqual(states(events)[-2:], ["alerted", "done"])
        alerts = [e for e in events if e["type"] == "alert"]
        self.assertEqual(len(alerts), 1)
        self.assertIn("Bedtime", alerts[0]["message"])
        # Prompt 2 is silent: shown on screen, nothing spoken after "your turn"
        self.assertEqual(robot.screen[0], juno.SILENT_TEXT)
        self.assertIsNone(robot.screen[-1])  # face restored
        idx = robot.said.index(juno.LINES["your_turn"])
        self.assertEqual(robot.said[idx + 1:], [])
        self.assertNotIn("juno_high_five", robot.gestures)
        self.assertEqual(store.streak, 0)

    def test_never_more_than_two_prompts_and_never_louder(self):
        brain, robot, _, events, _ = make([])
        brain.run_dose("morning")
        prompts = [e["prompts"] for e in events if e["type"] == "state"]
        self.assertLessEqual(max(prompts), 2)
        self.assertEqual(robot.said.count(juno.LINES["your_turn"]), 1)

    def test_done_on_silent_prompt_counts(self):
        # choose window: 3 empty listens (12 s / 5 s chunks), confirm: 4 empty, then "done"
        brain, robot, _, events, _ = make([""] * 3 + [""] * 4 + ["done"])
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "confirmed")
        self.assertEqual(entry["prompts"], 2)

    def test_later_is_not_ignoring(self):
        brain, robot, _, events, _ = make(["later", "", "", "", "now", "done"])
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "confirmed")
        self.assertIn("later_wait", states(events))
        self.assertEqual(entry["prompts"], 1)
        self.assertIn(juno.LINES["later_ok"], robot.said)

    def test_later_then_no_answer_offers_once_more_and_continues(self):
        brain, robot, _, events, _ = make(["later"] + [""] * 3 + [""] * 4 + ["done"])
        entry = brain.run_dose("morning")
        self.assertIn(juno.LINES["offer_again"], robot.said)
        self.assertEqual(entry["result"], "confirmed")

    def test_operator_backup_done(self):
        brain, robot, _, events, commands = make([])

        def press_done(n):
            if n == 5:  # during the wait for "done"
                commands.put({"action": "input", "word": "done"})

        robot.on_listen = press_done
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "confirmed")
        self.assertEqual(entry["mode"], "operator")

    def test_operator_force_alert(self):
        brain, robot, _, events, commands = make([])
        robot.on_listen = lambda n: commands.put({"action": "alert"}) if n == 1 else None
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "not_confirmed")
        self.assertEqual(len([e for e in events if e["type"] == "alert"]), 1)

    def test_no_false_dose_taken(self):
        # Words that don't mean "I finished" must never confirm a dose.
        brain, robot, _, _, _ = make(["now", "ready", "banana", "I don't know", "later", "no", "puppy"] * 5)
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "not_confirmed")

    def test_yes_counts_as_done_after_a_moment(self):
        # choose: "now"; confirm: "yes" right away is ignored (agreement), "yes" later counts.
        brain, robot, _, events, _ = make(["now", "yes", "", "", "yes"])
        brain.listen_chunk = 1.0
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "confirmed")
        self.assertEqual(entry["mode"], "voice")
        heard = [e for e in events if e["type"] == "heard"]
        self.assertEqual(len(heard), 3)  # now, early yes (ignored), later yes

    def test_early_yes_alone_does_not_confirm(self):
        brain, robot, _, _, _ = make(["now", "yes"])
        brain.listen_chunk = 1.0
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "not_confirmed")

    def test_yes_at_choice_means_now(self):
        brain, robot, _, events, _ = make(["yes", "done"])
        brain.run_dose("morning")
        self.assertNotIn("later_wait", states(events))

    def test_photo_mode_takes_one_photo(self):
        brain, robot, _, events, _ = make(["now", "done"], config={"mode": "photo"})
        entry = brain.run_dose("morning")
        self.assertEqual(robot.photos, 1)
        self.assertEqual(entry["mode"], "voice")
        self.assertTrue(entry["photo"])
        self.assertEqual(len([e for e in events if e["type"] == "photo"]), 1)

    def test_voice_mode_never_uses_camera(self):
        brain, robot, _, _, _ = make(["now", "done"])
        brain.run_dose("morning")
        self.assertEqual(robot.photos, 0)

    def test_gesture_and_say_commands_during_routine(self):
        brain, robot, _, _, commands = make(["now", "done"])
        commands.put({"action": "gesture", "name": "juno_wait"})
        commands.put({"action": "say", "text": "Hi there"})
        brain.run_dose("morning")
        self.assertIn("Hi there", robot.said)
        self.assertIn("juno_wait", robot.gestures)

    def test_settings_command_saves_and_emits_config(self):
        with tempfile.TemporaryDirectory() as d:
            brain, _, store, events, _ = make(store_dir=d)
            brain.handle_command({"action": "set", "mode": "photo", "face": "cat", "demo_timing": False})
            self.assertEqual(store.config["mode"], "photo")
            saved = json.loads((Path(d) / "config.json").read_text())
            self.assertEqual(saved["face"], "cat")
            self.assertFalse(saved["demo_timing"])
            self.assertEqual(events[-1]["type"], "config")

    def test_every_gesture_used_exists_on_the_robot(self):
        brain, robot, _, _, _ = make(["later", "", "", "", "now", "done"])
        brain.run_dose("morning")
        for g in set(robot.gestures):
            self.assertIn(g, gd.BASIC_GESTURES, g)


class TestGestures(unittest.TestCase):
    MOTORS = {"neck", "torso", "left_shoulder", "right_shoulder", "left_elbow", "right_elbow"}

    def test_six_gestures_valid(self):
        self.assertEqual(sorted(juno.JUNO_GESTURE_DEFS), sorted(
            ["juno_hello", "juno_point", "juno_choose", "juno_my_turn", "juno_wait", "juno_high_five"]))
        for name, seq in juno.JUNO_GESTURE_DEFS.items():
            times = [k["time"] for k in seq]
            self.assertEqual(times, sorted(times), name)
            for k in seq:
                for motor, v in k["motors"].items():
                    self.assertIn(motor, self.MOTORS, name)
                    self.assertTrue(-1.0 <= v <= 1.0, (name, motor, v))

    def test_registration_keeps_professors_gestures(self):
        table = {"wave_hello": []}
        juno.register_gestures(table)
        self.assertIn("wave_hello", table)
        self.assertIn("juno_point", table)

    def test_gesture_file_is_unmodified(self):
        # The fleet updater overwrites this file; Juno must not depend on editing it.
        src = (ROOT / "src/gigi/expression/gesture_definitions.py").read_text()
        self.assertNotIn("juno_", src)


class TestStreak(unittest.TestCase):
    def test_consecutive_days(self):
        with tempfile.TemporaryDirectory() as d:
            for i, day in enumerate([dt.date(2026, 12, 6), dt.date(2026, 12, 7), dt.date(2026, 12, 8)]):
                brain, robot, store, _, _ = make(["now", "done"], today=day, store_dir=d)
                brain.run_dose("morning")
                self.assertEqual(store.streak, i + 1)
            self.assertIn(juno.LINES["celebrate_n"].format(name="", n=3), robot.said)

    def test_second_dose_same_day_does_not_double_count(self):
        with tempfile.TemporaryDirectory() as d:
            make(["now", "done"], store_dir=d)[0].run_dose("morning")
            brain, robot, store, _, _ = make(["now", "done"], store_dir=d)
            brain.run_dose("bedtime")
            self.assertEqual(store.streak, 1)
            self.assertIn(juno.LINES["celebrate_same_day"].format(name=""), robot.said)

    def test_gap_resets_and_miss_resets(self):
        with tempfile.TemporaryDirectory() as d:
            make(["now", "done"], today=dt.date(2026, 12, 1), store_dir=d)[0].run_dose("morning")
            brain, _, store, _, _ = make(["now", "done"], today=dt.date(2026, 12, 5), store_dir=d)
            brain.run_dose("morning")
            self.assertEqual(store.streak, 1)
            brain, _, store, _, _ = make([], today=dt.date(2026, 12, 5), store_dir=d)
            brain.run_dose("bedtime")
            self.assertEqual(store.streak, 0)

    def test_corrupt_state_file_does_not_crash(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "state.json").write_text("{not json")
            store = juno.JunoStore(Path(d))
            self.assertEqual(store.streak, 0)


class TestLoopAndSchedule(unittest.TestCase):
    def test_run_forever_starts_on_console_request(self):
        brain, robot, _, events, commands = make(["now", "done"])
        commands.put({"action": "start_dose", "dose": "bedtime"})
        brain.run_forever(max_doses=1)
        self.assertEqual(events[3]["type"], "config")
        self.assertEqual(states(events)[:2], ["greet", "waiting_window"])
        self.assertEqual([e for e in events if e["type"] == "log"][0]["dose"], "bedtime")

    def test_schedule_off_by_default(self):
        brain, *_ = make()
        self.assertIsNone(brain.due_dose(dt.datetime(2026, 12, 8, 8, 5)))

    def test_schedule_when_enabled(self):
        brain, *_ = make(config={"auto_schedule": True})
        self.assertEqual(brain.due_dose(dt.datetime(2026, 12, 8, 8, 5)), "morning")
        self.assertEqual(brain.due_dose(dt.datetime(2026, 12, 8, 20, 30)), "bedtime")
        self.assertIsNone(brain.due_dose(dt.datetime(2026, 12, 8, 12, 0)))

    def test_stop_command(self):
        brain, *_ = make()
        with self.assertRaises(juno.Stopped):
            brain.handle_command({"action": "stop"})


class TestGestureEditor(unittest.TestCase):
    def setUp(self):
        self._saved = json.loads(json.dumps(juno.JUNO_GESTURE_DEFS))

    def tearDown(self):
        juno.JUNO_GESTURE_DEFS.clear()
        juno.JUNO_GESTURE_DEFS.update(self._saved)

    def test_clean_frames_clamps_and_validates(self):
        out = juno.clean_frames([{"time": 0.5, "motors": {"neck": 3, "torso": -2}}, {"time": 1.0, "motors": {}}])
        self.assertEqual(out[0]["motors"], {"neck": 1.0, "torso": -1.0})
        for bad in ([], [{"time": 0}], [{"time": 1}, {"time": 0.5}], [{"time": 1, "motors": {"tail": 0.2}}],
                    [{"time": 99}], "x", [{"time": t / 10} for t in range(1, 40)]):
            with self.assertRaises(ValueError, msg=str(bad)[:40]):
                juno.clean_frames(bad)

    def test_pose_and_play_send_keyframes_to_robot(self):
        brain, robot, *_ = make()
        brain.handle_command({"action": "pose", "motors": {"right_shoulder": 0.5, "neck": -0.3}})
        self.assertEqual(robot.gestures[-1], [{"time": 0.6, "motors": {"right_shoulder": 0.5, "neck": -0.3}}])
        frames = [{"time": 0.8, "motors": {"right_shoulder": 0.4}}, {"time": 1.6, "motors": {"right_shoulder": 0.0}}]
        brain.handle_command({"action": "play_frames", "frames": frames})
        self.assertEqual(robot.gestures[-1], frames)

    def test_bad_pose_reports_error_and_does_not_move(self):
        brain, robot, _, events, _ = make()
        brain.handle_command({"action": "pose", "motors": {"tail": 1}})
        self.assertEqual(robot.gestures, [])
        self.assertEqual(events[-1]["type"], "error")

    def test_save_persists_and_reloads_and_resets(self):
        with tempfile.TemporaryDirectory() as d:
            brain, _, _, events, _ = make(store_dir=d)
            new = [{"time": 1.0, "motors": {"right_shoulder": 0.55, "neck": -0.6}}]
            brain.handle_command({"action": "save_gesture", "name": "juno_point", "frames": new})
            self.assertEqual(juno.JUNO_GESTURE_DEFS["juno_point"], new)
            saved = json.loads((Path(d) / "gestures.json").read_text())
            self.assertEqual(list(saved), ["juno_point"])  # only changed gestures are stored
            self.assertEqual(events[-1]["type"], "gestures")
            # simulate a restart
            juno.JUNO_GESTURE_DEFS["juno_point"] = juno.DEFAULT_GESTURE_DEFS["juno_point"]
            juno.load_gesture_overrides(Path(d))
            self.assertEqual(juno.JUNO_GESTURE_DEFS["juno_point"], new)
            brain.handle_command({"action": "reset_gesture", "name": "juno_point"})
            self.assertEqual(juno.JUNO_GESTURE_DEFS["juno_point"], juno.DEFAULT_GESTURE_DEFS["juno_point"])
            self.assertEqual(json.loads((Path(d) / "gestures.json").read_text()), {})

    def test_unknown_gesture_name_rejected(self):
        brain, _, _, events, _ = make()
        brain.handle_command({"action": "save_gesture", "name": "dance", "frames": [{"time": 1, "motors": {}}]})
        self.assertEqual(events[-1]["type"], "error")

    def test_corrupt_gestures_file_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "gestures.json").write_text('{"juno_point": [{"time": -5}]}')
            juno.load_gesture_overrides(Path(d))
            self.assertEqual(juno.JUNO_GESTURE_DEFS["juno_point"], juno.DEFAULT_GESTURE_DEFS["juno_point"])

    def test_get_gestures(self):
        brain, _, _, events, _ = make()
        brain.handle_command({"action": "get_gestures"})
        self.assertEqual(set(events[-1]["defs"]), set(juno.JUNO_GESTURE_DEFS))


class TestFaceAndCamera(unittest.TestCase):
    def test_child_picks_face_by_voice(self):
        brain, robot, store, events, _ = make(["I want the cat"])
        brain.handle_command({"action": "ask_face"})
        self.assertEqual(robot.faces, ["cat"])
        self.assertEqual(store.config["face"], "cat")
        self.assertIn(juno.LINES["face_cat"], robot.said)

    def test_no_answer_keeps_face(self):
        brain, robot, store, _, _ = make([])
        brain.handle_command({"action": "ask_face"})
        self.assertFalse(getattr(robot, "faces", []))
        self.assertIn(juno.LINES["face_none"], robot.said)

    def test_operator_sets_face(self):
        brain, robot, store, events, _ = make()
        brain.handle_command({"action": "set", "face": "bear"})
        self.assertEqual(robot.faces, ["bear"])
        brain.handle_command({"action": "set", "face": "bear"})  # same face: no reload
        self.assertEqual(robot.faces, ["bear"])
        brain.handle_command({"action": "set", "face": "dragon"})
        self.assertEqual(robot.faces, ["bear"])

    def test_test_photo_is_not_saved(self):
        brain, robot, _, events, _ = make()
        brain.handle_command({"action": "test_photo"})
        self.assertEqual(events[-1]["type"], "test_photo")
        self.assertEqual(robot.saved_photos, 0)


class TestClock(unittest.TestCase):
    def test_console_time_fixes_robot_clock(self):
        # Robot clock is 48 days behind; the console's time must win for dates and log times.
        clock = FakeClock()
        robot = FakeRobot(clock, ["now", "done"])
        store = juno.JunoStore(None)
        events, q = [], queue.Queue()
        brain = juno.JunoBrain(robot, store, events.append, q, clock=clock)
        brain.handle_command({"action": "start_dose", "dose": "morning", "now": "2026-12-08T09:15:00"})
        self.assertEqual(brain.today(), dt.date(2026, 12, 8))
        entry = brain.run_dose("morning")
        self.assertTrue(entry["time"].startswith("2026-12-08T09:1"), entry["time"])

    def test_bad_console_time_is_ignored(self):
        brain, *_ = make()
        brain.handle_command({"action": "set", "now": "not a date"})
        self.assertEqual(brain.clock_offset, dt.timedelta(0))

    def test_ready_event_first(self):
        brain, robot, _, events, commands = make(["now", "done"])
        commands.put({"action": "start_dose"})
        brain.run_forever(max_doses=1)
        self.assertEqual(events[0]["state"], "greet")  # running from the first moment
        self.assertEqual(events[1]["type"], "mic")
        self.assertEqual(events[2], {"type": "ready"})


class TestFaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("faces", ROOT / "src/gigi/activities/juno/common/faces.py")
        cls.faces = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.faces)

    def test_only_eyes_and_mouth_change(self):
        import numpy as np
        f, H = self.faces, 720
        e, n, m = (0, int(H * .41)), (int(H * .41), int(H * .65)), (int(H * .65), H)
        for animal in f.ANIMALS:
            F = {i: np.asarray(f.draw_frame(animal, i)) for i in range(1, 16)}
            for i in range(2, 16):
                self.assertTrue(np.array_equal(F[i][n[0]:n[1]], F[1][n[0]:n[1]]), (animal, i, "nose"))
                if i not in f.MOUTH:
                    self.assertTrue(np.array_equal(F[i][m[0]:m[1]], F[1][m[0]:m[1]]), (animal, i, "mouth"))
                if i not in f.BLINK and i not in f.LOOK:
                    self.assertTrue(np.array_equal(F[i][e[0]:e[1]], F[1][e[0]:e[1]]), (animal, i, "eyes"))
            self.assertFalse(np.array_equal(F[4][e[0]:e[1]], F[1][e[0]:e[1]]), "blink must close eyes")
            for talk in (2, 3, 4):
                self.assertFalse(np.array_equal(F[talk][m[0]:m[1]], F[1][m[0]:m[1]]), "mouth must move")

    def test_files_and_character_entries(self):
        f = self.faces
        with tempfile.TemporaryDirectory() as d:
            written = f.ensure_faces(Path(d))
            self.assertEqual(len(written), 45)
            self.assertTrue((Path(d) / "juno_cat face.015.png").exists())
            self.assertEqual(f.ensure_faces(Path(d)), [])  # already there: nothing redrawn
        table = f.register_characters({})
        self.assertEqual(sorted(table), ["juno_bear", "juno_cat", "juno_pup"])
        seq = dict(table["juno_pup"]["part_sequence"]["Eyes"])
        for needed in ("idle", "blink", "look_left", "look_right", "look_up", "look_down"):
            self.assertIn(needed, seq)  # Gigi randomly requests looks when face tracking is off
        self.assertIn("talk", dict(table["juno_pup"]["part_sequence"]["Mouth"]))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # needed for dataclasses
    spec.loader.exec_module(mod)
    return mod


sipmod = _load("juno_sip", "src/gigi/activities/juno/common/sip.py")
listenmod = _load("juno_listener", "src/gigi/activities/juno/common/listener.py")


class TestSipTracker(unittest.TestCase):
    FACE = (0.4, 0.2, 0.6, 0.5)  # face box in image coordinates
    MOUTH = (0.5, 0.45)          # a point near the mouth
    AWAY = (0.9, 0.9)            # hand on the table

    def run_seq(self, seq, tracker=None):
        t = tracker or sipmod.SipTracker()
        out = False
        for time_s, face, pts in seq:
            out = t.update(time_s, face, pts)
        return out

    def test_hand_held_at_mouth_is_a_sip(self):
        seq = [(i * 0.125, self.FACE, [self.MOUTH]) for i in range(10)]  # 1.1 s
        self.assertTrue(self.run_seq(seq))

    def test_quick_wave_past_face_is_not(self):
        seq = [(0.0, self.FACE, [self.MOUTH]), (0.2, self.FACE, [self.MOUTH]), (0.6, self.FACE, [self.AWAY]),
               (1.4, self.FACE, [self.AWAY])]
        self.assertFalse(self.run_seq(seq))

    def test_hand_on_table_is_not(self):
        self.assertFalse(self.run_seq([(i * 0.1, self.FACE, [self.AWAY]) for i in range(30)]))

    def test_cup_hiding_face_still_counts(self):
        # Face seen once, then hidden by the cup while the hand stays at the mouth.
        seq = [(0.0, self.FACE, [])] + [(0.1 + i * 0.125, None, [self.MOUTH]) for i in range(9)]
        self.assertTrue(self.run_seq(seq))

    def test_face_memory_expires(self):
        seq = [(0.0, self.FACE, [])] + [(3.0 + i * 0.125, None, [self.MOUTH]) for i in range(10)]
        self.assertFalse(self.run_seq(seq))

    def test_one_missed_frame_does_not_reset(self):
        seq = [(i * 0.125, self.FACE, [] if i == 4 else [self.MOUTH]) for i in range(9)]
        self.assertTrue(self.run_seq(seq))

    def test_no_face_ever_is_not(self):
        self.assertFalse(self.run_seq([(i * 0.1, None, [self.MOUTH]) for i in range(30)]))


class TestMicSafety(unittest.TestCase):
    """Lessons from feeding real speech through the real Vosk model (Dec 2)."""

    def test_not_done_is_not_done(self):
        for t in ("not done", "not quite done", "I'm not done yet", "not yet", "I didn't"):
            self.assertIsNone(juno.classify(t), t)

    def test_done_words_never_react_instantly(self):
        # Instant (mid-sentence) reaction is only for low-risk words.
        for w in ("done", "finished", "did", "took", "yes", "yeah", "okay"):
            self.assertNotIn(w, listenmod.INSTANT)
        for w in ("now", "later", "pup", "cat", "bear"):
            self.assertIn(w, listenmod.INSTANT)

    def test_confidence_is_all_or_nothing(self):
        f = listenmod.KeywordListener._confident_text
        sure = {"result": [{"word": "[unk]", "conf": 1.0}, {"word": "done", "conf": 1.0}]}
        shaky = {"result": [{"word": "i'm", "conf": 0.48}, {"word": "done", "conf": 0.9}]}
        self.assertEqual(f(sure), "done")
        self.assertEqual(f(shaky), "")  # dropping just "i'm" would invent a "done"
        self.assertEqual(f({"text": "not now"}), "not now")  # older Vosk without word details

    def test_downsampling_filter(self):
        import numpy as np
        taps = listenmod.lowpass_taps(3)
        self.assertAlmostEqual(float(taps.sum()), 1.0, places=5)
        t = np.arange(4800) / 48000
        hiss = np.sin(2 * np.pi * 12000 * t)  # above 8 kHz: must not fold into speech range
        out = np.convolve(hiss, taps, mode="valid")[::3]
        self.assertLess(float(np.abs(out).max()), 0.05)

    def test_echo_of_say_done_is_ignored(self):
        # "done" heard in the first 1.5 s after "...then say done" is Juno's own echo.
        brain, robot, _, _, _ = make(["now", "done"])
        brain.listen_chunk = 1.0
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "not_confirmed")
        brain, robot, _, _, _ = make(["now", "", "done"])
        brain.listen_chunk = 1.0
        self.assertEqual(brain.run_dose("morning")["result"], "confirmed")

    def test_mic_status_reported_while_listening(self):
        brain, robot, _, events, _ = make(["now", "", "done"])
        robot.mic_info = lambda: {"mode": "keywords", "detail": "x", "level": 0.2, "last": "now", "missing": []}
        brain.run_dose("morning")
        mics = [e for e in events if e["type"] == "mic"]
        self.assertTrue(mics and mics[-1]["level"] == 0.2)


class TestListenerGrammar(unittest.TestCase):
    def test_every_grammar_phrase_means_something(self):
        for phrase in listenmod.GRAMMAR:
            self.assertIsNotNone(juno.classify(phrase), phrase)

    def test_mute_tail(self):
        l = listenmod.KeywordListener("/nonexistent")
        l.mute(True)
        self.assertTrue(l.is_muted())
        l.mute(False)
        self.assertTrue(l.is_muted())  # short echo tail
        time.sleep(listenmod.MUTE_TAIL_S + 0.05)
        self.assertFalse(l.is_muted())

    def test_missing_model_falls_back(self):
        l = listenmod.KeywordListener("/nonexistent")
        self.assertFalse(l.start())
        self.assertTrue(l.error)


class SipRobot(FakeRobot):
    """FakeRobot with the optional screen and camera features."""

    def __init__(self, clock, utterances=(), sip_after_listens=None, sip_ok=True):
        super().__init__(clock, utterances)
        self.cards, self.ears, self.pickers, self.celebrations = [], [], [], []
        self.sip_after = sip_after_listens
        self.sip_ok = sip_ok
        self.watching = False
        self.sip_starts = 0

    def card(self, text):
        self.cards.append(text)

    def picker(self, on):
        self.pickers.append(on)

    def celebrate(self, name, streak, with_photo):
        self.celebrations.append((name, streak, with_photo))

    def listening(self, on):
        self.ears.append(on)

    def start_sip(self):
        self.sip_starts += 1
        self.watching = self.sip_ok
        return self.sip_ok

    def sip_seen(self):
        return self.watching and self.sip_after is not None and self.listens >= self.sip_after

    def stop_sip(self):
        self.watching = False


def make_sip(utterances=(), **kw):
    clock = FakeClock()
    robot = SipRobot(clock, utterances, **kw)
    store = juno.JunoStore(None)
    store.config["mode"] = "photo"
    events, q = [], queue.Queue()
    return juno.JunoBrain(robot, store, events.append, q, clock=clock), robot, store, events


class TestCameraRoutine(unittest.TestCase):
    def test_sip_confirms_dose(self):
        brain, robot, store, events = make_sip(["now"], sip_after_listens=3)
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "confirmed")
        self.assertEqual(entry["mode"], "camera")
        self.assertIn(juno.LINES["saw_sip"], robot.said)
        self.assertIn(juno.LINES["your_turn_camera"], robot.said)
        self.assertFalse(robot.watching)  # camera turned off again
        self.assertTrue(entry.get("photo"))

    def test_no_sip_still_accepts_done(self):
        brain, robot, _, _ = make_sip(["now", "", "", "", "done"], sip_after_listens=None)
        entry = brain.run_dose("morning")
        self.assertEqual(entry["mode"], "voice")

    def test_camera_failure_falls_back_to_voice(self):
        brain, robot, _, events = make_sip(["now", "done"], sip_ok=False)
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "confirmed")
        self.assertIn(juno.LINES["your_turn"], robot.said)
        self.assertTrue(any(e["type"] == "error" and "voice" in e["message"] for e in events))

    def test_voice_mode_never_starts_camera(self):
        brain, robot, store, _ = make_sip(["now", "done"])
        store.config["mode"] = "voice"
        brain.run_dose("morning")
        self.assertEqual(robot.sip_starts, 0)

    def test_cards_and_listening_icon(self):
        brain, robot, _, _ = make_sip(["now", "done"])
        brain.store.config["mode"] = "voice"
        brain.run_dose("morning")
        shown = [c for c in robot.cards if c]
        self.assertEqual(shown[0], juno.CARDS["greet"])
        self.assertIn(juno.CARDS["choose"], shown)
        self.assertTrue(any(c.startswith("Your turn!\n0:") for c in shown))  # countdown
        self.assertEqual(robot.celebrations, [("", 1, False)])  # confetti screen replaces the old "Day N" card
        self.assertIsNone(robot.cards[-1])  # cleared at the end
        self.assertTrue(robot.ears[0] and robot.ears[-1] is False)
        for c in shown:
            self.assertTrue(c.isascii(), c)  # robot font is ASCII only

    def test_my_turn_mime_before_pointing(self):
        brain, robot, _, _ = make_sip(["now", "done"])
        brain.store.config["mode"] = "voice"
        brain.run_dose("morning")
        i = robot.said.index(juno.LINES["my_turn"])
        self.assertEqual(robot.said[i + 1], juno.LINES["gulp"])
        self.assertEqual(robot.gestures[2:4], ["juno_my_turn", "juno_point"])

    def test_child_name_in_greeting(self):
        brain, robot, _, _ = make_sip(["now", "done"])
        brain.handle_command({"action": "set", "child_name": "Maya<script>"})
        brain.run_dose("bedtime")
        self.assertEqual(robot.said[0], "Good evening, Mayascript! It's medicine time.")


class TestFacePickerAndCelebration(unittest.TestCase):
    def test_picker_shown_while_listening_then_hidden(self):
        brain, robot, store, _ = make_sip(["kitty"])
        brain.ask_face()
        self.assertEqual(robot.pickers, [True, False])
        self.assertEqual(robot.faces, ["cat"])
        self.assertEqual(store.config["face"], "cat")

    def test_operator_face_button_answers_the_question(self):
        brain, robot, store, events = make_sip([])
        robot.on_listen = lambda n: brain.commands.put({"action": "set", "face": "bear"}) if n == 1 else None
        word = brain.ask_face()
        self.assertEqual(word, "bear")
        self.assertEqual(robot.faces, ["bear"])  # swapped once, not twice
        self.assertIn(juno.LINES["face_bear"], robot.said)
        self.assertNotIn(juno.LINES["face_none"], robot.said)

    def test_celebration_gets_name_streak_and_photo(self):
        brain, robot, store, _ = make_sip(["now"], sip_after_listens=3)
        store.config["child_name"] = "Maya"
        brain.run_dose("morning")
        self.assertEqual(robot.celebrations, [("Maya", 1, True)])
        self.assertIn("High five, Maya! That's one day in a row.", robot.said)

    def test_no_blocking_wait_gesture_after_your_turn(self):
        brain, robot, store, _ = make_sip(["now", "done"])
        store.config["mode"] = "voice"
        brain.run_dose("morning")
        self.assertNotIn("juno_wait", robot.gestures)  # it held up listening for ~4 s


class TestScreens(unittest.TestCase):
    def test_picker_and_celebration_frames(self):
        try:
            import cv2  # noqa: F401
        except Exception:
            self.skipTest("OpenCV not installed")
        import numpy as np
        faces = _load("juno_faces2", "src/gigi/activities/juno/common/faces.py")
        cel = _load("juno_celebrate", "src/gigi/activities/juno/common/celebrate.py")
        pick = cel.picker_image(faces)
        self.assertEqual(pick.shape, (720, 1280, 3))
        photo = np.full((480, 640, 3), 128, np.uint8)
        for kw in ({"photo_bgr": photo}, {"smile_rgb": faces.draw_frame("cat", 9)}, {}):
            c = cel.Celebration(name="Alexandra", streak=9, seed=1, **kw)
            frames = c.frames()
            self.assertGreater(len(frames), 20)
            self.assertEqual(frames[5].shape, (720, 1280, 3))
            self.assertFalse(np.array_equal(frames[3], frames[10]))  # confetti moves


class TestSupplyAndParent(unittest.TestCase):
    def test_refill_countdown_and_runs_out(self):
        with tempfile.TemporaryDirectory() as d:
            brain, robot, store, events, _ = make(["now", "done"], store_dir=d)
            brain.handle_command({"action": "set_supply", "doses": 10})
            brain.run_dose("morning")
            sup = [e for e in events if e["type"] == "supply"][-1]
            self.assertEqual(sup["doses_left"], 9)
            self.assertEqual(sup["per_day"], 2)
            self.assertEqual(sup["runs_out"], "2026-12-12")  # 9 doses / 2 a day = 4 days from Dec 8
            store2 = juno.JunoStore(Path(d))
            self.assertEqual(store2.supply["doses_left"], 9)  # survives restart

    def test_missed_dose_does_not_use_medicine(self):
        brain, robot, store, events, _ = make([])
        brain.handle_command({"action": "set_supply", "doses": 10})
        brain.run_dose("morning")
        self.assertEqual(store.supply["doses_left"], 10)

    def test_count_check_flags_mismatch(self):
        brain, robot, store, events, _ = make(["now", "done"])
        brain.handle_command({"action": "set_supply", "doses": 10})
        brain.run_dose("morning")  # Juno expects 9 left
        brain.handle_command({"action": "count_check", "counted": 10})
        check = [e for e in events if e["type"] == "supply"][-1]["last_check"]
        self.assertEqual((check["expected"], check["counted"], check["diff"]), (9, 10, 1))
        self.assertEqual(store.supply["doses_left"], 10)  # the hand count becomes the truth

    def test_bad_numbers_rejected(self):
        brain, _, store, events, _ = make()
        for bad in ({"action": "set_supply", "doses": "lots"}, {"action": "count_check", "counted": -3}):
            brain.handle_command(bad)
            self.assertEqual(events[-1]["type"], "error")
        self.assertIsNone(store.supply["doses_left"])

    def test_parent_confirm(self):
        brain, robot, store, events, _ = make(["now", "done"])
        entry = brain.run_dose("morning")
        brain.handle_command({"action": "parent_confirm", "id": entry["id"]})
        self.assertEqual(events[-1], {"type": "log_update", "id": entry["id"], "parent_confirmed": True})
        self.assertTrue(store.log[-1]["parent_confirmed"])
        n = len(events)
        brain.handle_command({"action": "parent_confirm", "id": "nope"})
        self.assertEqual(len(events), n)

    def test_entries_have_unique_ids(self):
        brain, *_ = make(["now", "done", "now", "done"])
        a = brain.run_dose("morning")
        b = brain.run_dose("bedtime")
        self.assertNotEqual(a["id"], b["id"])


class TestHelloAndHome(unittest.TestCase):
    def test_hello_sends_full_picture(self):
        brain, robot, store, events, _ = make(["now", "done"])
        brain.run_dose("morning")
        brain.state = "waiting_window"
        events.clear()
        brain.handle_command({"action": "hello"})
        types = [e["type"] for e in events]
        for t in ("ready", "config", "gestures", "streak", "supply", "log_full", "mic"):
            self.assertIn(t, types)
        self.assertEqual(len([e for e in events if e["type"] == "log_full"][0]["entries"]), 1)

    def test_hello_mid_routine_reports_state(self):
        brain, _, _, events, _ = make()
        brain.state = "wait_confirm"
        brain.handle_command({"action": "hello"})
        self.assertEqual(events[0]["type"], "state")
        self.assertEqual(events[0]["state"], "wait_confirm")

    def test_power_on_flag(self):
        with tempfile.TemporaryDirectory() as d:
            brain, _, _, events, _ = make(store_dir=d)
            brain.handle_command({"action": "set", "home": True})
            self.assertTrue((Path(d) / "home_activity").exists())
            self.assertTrue(events[-1]["home"])
            brain.handle_command({"action": "set", "home": False})
            self.assertFalse((Path(d) / "home_activity").exists())
            self.assertFalse(events[-1]["home"])

    def test_boot_greeting_then_face_choice(self):
        brain, robot, store, events, commands = make(["kitty", "now", "done"])
        store.config["child_name"] = "Maya"
        commands.put({"action": "start_dose"})
        brain.run_forever(max_doses=1, greet=True)
        self.assertEqual(robot.said[0], "Hi, Maya! I'm Juno.")
        self.assertEqual(robot.said[1], juno.LINES["ask_face_boot"])
        self.assertEqual(robot.faces, ["cat"])  # "kitty" counts as cat
        self.assertIn("choose_face", states(events))
        self.assertNotIn("idle", states(events))

    def test_face_choice_can_be_switched_off(self):
        brain, robot, store, _, commands = make(["now", "done"])
        store.config["ask_face_on_boot"] = False
        commands.put({"action": "start_dose"})
        brain.run_forever(max_doses=1, greet=True)
        self.assertNotIn(juno.LINES["ask_face_boot"], robot.said)

    def test_hello_during_boot_never_says_idle(self):
        brain, robot, _, events, commands = make([])
        commands.put({"action": "hello"})  # the website connects while Juno asks for a face
        brain.run_forever(max_doses=0, greet=True)
        first_state = [e for e in events if e["type"] == "state"][0]["state"]
        self.assertEqual(first_state, "greet")
        hello_reply = [e for e in events if e["type"] in ("state", "ready")]
        self.assertTrue(all(e.get("state") != "idle" for e in hello_reply))


class TestControlChannel(unittest.TestCase):
    def test_udp_commands_and_event_lines(self):
        q = queue.Queue()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        juno.start_control_listener(q, port)
        time.sleep(0.1)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(b"not json", ("127.0.0.1", port))
            s.sendto(json.dumps({"action": "input", "word": "done"}).encode(), ("127.0.0.1", port))
        msg = q.get(timeout=2)
        self.assertIsInstance(msg.pop("_rx"), float)  # arrival time, for the laptop-mic echo guard
        self.assertEqual(msg, {"action": "input", "word": "done"})


class TestEyesVsMic(unittest.TestCase):
    """Blinking eyes must never cost the mic words."""

    def _adapter(self):
        a = juno.GigiAdapter.__new__(juno.GigiAdapter)
        a.eyes_while_listening, a._eye_drops, a.emit = True, [], lambda e: None
        a.listener = types.SimpleNamespace(notice="")
        return a

    def test_eyes_pause_while_listening_after_repeated_drops(self):
        a = self._adapter()
        a._check_eye_cost(1)
        a._check_eye_cost(1)
        self.assertTrue(a.eyes_while_listening)  # a couple of blips: keep blinking
        a._check_eye_cost(1)
        self.assertFalse(a.eyes_while_listening)
        self.assertIn("Paused the blinking eyes", a.listener.notice)

    def test_old_drops_are_forgotten(self):
        a = self._adapter()
        a._eye_drops = [time.monotonic() - 60] * 5
        a._check_eye_cost(1)
        self.assertTrue(a.eyes_while_listening)

    def test_mic_has_a_safety_buffer(self):
        self.assertGreaterEqual(listenmod.STREAM_BUFFER_S, 0.5)


class TestLiveMic(unittest.TestCase):
    """Live Mic tab: laptop/AirPods words, mic tools, and the listener's helpers."""

    def test_laptop_mic_word_confirms_dose_as_voice(self):
        brain, robot, _, events, q = make([])
        orig = robot.listen

        def listen(seconds):
            if robot.listens == 0:
                q.put({"command": "juno", "action": "heard_remote", "text": "Now", "source": "laptop"})
            elif robot.listens == 3:
                q.put({"command": "juno", "action": "heard_remote", "text": "I'm done", "source": "airpods"})
            return orig(seconds)

        robot.listen = listen
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "confirmed")
        self.assertEqual(entry["mode"], "voice")
        remote = [e for e in events if e.get("type") == "hear" and e.get("kind") == "remote"]
        self.assertEqual([e["src"] for e in remote], ["laptop", "airpods"])

    def test_laptop_mic_ignores_juno_own_voice(self):
        brain, robot, _, events, q = make([])
        robot.was_speaking = lambda at: True
        brain.handle_command({"action": "heard_remote", "text": "done", "_rx": 1.0})
        self.assertEqual(len(brain._remote_heard), 0)
        self.assertEqual(events[-1]["kind"], "ignored")

    def test_stale_laptop_words_are_dropped(self):
        brain, robot, _, events, q = make([])
        brain.handle_command({"action": "heard_remote", "text": "done"})  # said before any question
        brain.listen_chunk = 1.0
        self.assertEqual(brain.run_dose("morning")["result"], "not_confirmed")

    def test_mic_settings_saved_and_passed_to_robot(self):
        brain, robot, _, events, q = make([])
        calls = []
        robot.mic_command = lambda action, cmd: calls.append((action, dict(cmd))) or (
            {"type": "mic_hw", "ok": True} if action == "mic_hw" else None)
        brain.handle_command({"action": "mic_set", "gain": 4, "min_conf": 0.6})
        brain.handle_command({"action": "mic_hw", "percent": 90})
        self.assertEqual(brain.store.config["mic_gain"], 4)
        self.assertEqual(brain.store.config["mic_min_conf"], 0.6)
        self.assertEqual([c[0] for c in calls], ["mic_set", "mic_hw"])
        self.assertIn({"type": "mic_hw", "ok": True}, events)
        self.assertTrue(any(e.get("type") == "mic" for e in events))

    def test_listener_options_are_clamped(self):
        l = listenmod.KeywordListener("/nonexistent")
        l.set_options(gain=500, min_conf=0.1, highpass=False)
        self.assertEqual(l.gain, listenmod.GAIN_RANGE[1])
        self.assertEqual(l.min_conf, listenmod.CONF_RANGE[0])
        self.assertFalse(l.highpass)
        self.assertFalse(l.request_clip(3))  # not running: no recording

    def test_lower_confidence_threshold_accepts_word(self):
        f = listenmod.KeywordListener._confident_text
        r = {"result": [{"word": "done", "conf": 0.62}]}
        self.assertEqual(f(r), "")
        self.assertEqual(f(r, 0.6), "done")

    def test_live_events_only_while_watched(self):
        got = []
        l = listenmod.KeywordListener("/nonexistent", on_event=got.append)
        l._emit("done", "final")
        self.assertEqual(got, [])
        l.set_live(True)
        l._emit("done", "final", [{"w": "done", "c": 0.9}])
        self.assertEqual(got[-1]["kind"], "final")
        self.assertEqual(l.phrases.qsize(), 2)  # the routine hears it either way

    def test_clip_is_playable_wav_in_pieces(self):
        import base64, io, wave
        got = []
        l = listenmod.KeywordListener("/nonexistent", on_event=got.append)
        pcm = b"\x01\x00" * 16000 * 3
        l._send_clip(pcm)
        deadline = time.time() + 5
        deadline += 10  # pieces are paced so routine messages get through
        while time.time() < deadline and not (got and len(got) == got[0]["parts"]):
            time.sleep(0.05)
        self.assertGreater(len(got), 1)
        data = base64.b64decode("".join(p["data"] for p in sorted(got, key=lambda p: p["part"])))
        with wave.open(io.BytesIO(data)) as w:
            self.assertEqual((w.getframerate(), w.getnframes()), (8000, 24000))  # 3 s at 8 kHz

    def test_slow_bluetooth_never_blocks_juno(self):
        # The daemon forwards each line over Bluetooth; if that stalls, Juno must not.
        gate = threading.Event()
        written = []

        def stuck_write(event):
            gate.wait(5)
            written.append(event)

        w = juno.EventWriter(stuck_write)
        t = time.monotonic()
        w({"type": "state", "state": "greet"})
        for i in range(200):
            w({"type": "mic_level", "level": i / 200})
            w({"type": "hear", "kind": "partial", "text": "n"})
        w({"type": "hear", "kind": "final", "text": "done"})
        w({"type": "log", "result": "confirmed"})
        self.assertLess(time.monotonic() - t, 0.5)  # callers never waited
        gate.set()
        w.flush()
        types = [(e["type"], e.get("kind")) for e in written]
        self.assertIn(("hear", "final"), types)      # words Juno acted on are never dropped
        self.assertIn(("log", None), types)          # nor routine events
        self.assertLessEqual(sum(1 for e in written if e["type"] == "mic_level"), juno.EventWriter.LIVE_MAX)
        self.assertGreater(w.dropped, 300)

    def test_all_words_starts_off(self):
        l = listenmod.KeywordListener("/nonexistent")
        self.assertFalse(l.all_words)

    def test_highpass_removes_hum_keeps_speech(self):
        import numpy as np
        from scipy.signal import lfilter
        b, a = listenmod.highpass_coeffs(48000)
        t = np.arange(48000) / 48000
        hum = lfilter(b, a, np.sin(2 * np.pi * 30 * t))
        voice = lfilter(b, a, np.sin(2 * np.pi * 1000 * t))
        self.assertLess(np.abs(hum[4800:]).max(), 0.35)
        self.assertGreater(np.abs(voice[4800:]).max(), 0.95)


if __name__ == "__main__":
    unittest.main()


volmod = _load("juno_volume", "src/gigi/activities/juno/common/volume.py")


class TestVolume(unittest.TestCase):
    def test_soft_limit_never_clips_and_keeps_quiet_parts(self):
        import numpy as np
        x = np.linspace(-1, 1, 2001, dtype=np.float32)
        y = volmod.boost(x, 300)
        self.assertLessEqual(float(np.max(np.abs(y))), 1.0)
        quiet = np.float32(0.1)
        self.assertAlmostEqual(float(volmod.boost(np.array([quiet]), 200)[0]), 0.2, places=5)
        self.assertTrue(np.all(np.diff(y) >= 0))  # still smooth and in order

    def test_clamp(self):
        self.assertEqual(volmod.clamp_pct(999), 300)
        self.assertEqual(volmod.clamp_pct(10), 50)
        self.assertEqual(volmod.clamp_pct("x"), 200)

    def test_install_boosts_in_memory_and_follows_setting(self):
        import numpy as np
        played = []

        class Speech:
            def __init__(self):
                self.audio_objects = {"a.wav": {"data": np.array([0.1, 0.4], dtype=np.float32)}}

            def play_audio(self, file, *a, **k):
                played.append(self.audio_objects[file]["data"].copy())

        sp, pct = Speech(), [200]
        self.assertTrue(volmod.install(sp, lambda: pct[0]))
        self.assertFalse(volmod.install(sp, lambda: pct[0]))  # only once
        sp.play_audio("a.wav")
        pct[0] = 100
        sp.play_audio("a.wav")
        np.testing.assert_allclose(played[0], [0.2, 0.8], atol=1e-6)
        np.testing.assert_allclose(played[1], [0.1, 0.4], atol=1e-6)  # original kept

    def test_console_sets_volume(self):
        brain, _, store, events, _ = make()
        brain.handle_command({"action": "set", "volume": 1000})
        self.assertEqual(store.config["volume"], 300)
        self.assertEqual([e for e in events if e["type"] == "config"][-1]["volume"], 300)
        brain.handle_command({"action": "set", "volume": True})  # not a number
        self.assertEqual(store.config["volume"], 300)


idlemod = _load("juno_idle", "src/gigi/activities/juno/common/idle.py")


class TestIdleEyes(unittest.TestCase):
    def run_for(self, seconds, seed=1, step=0.02):
        import random
        eyes = idlemod.IdleEyes(0.0, random.Random(seed))
        out, t = [], 0.0
        while t < seconds:
            out.append((t, eyes.frame(t)))
            t += step
        return out

    def test_blinks_and_glances_at_a_natural_rate(self):
        frames = self.run_for(120)
        blinks = sum(1 for (_, a), (_, b) in zip(frames, frames[1:]) if b == ("blink", 0) and a[0] != "blink")
        looks = sum(1 for (_, a), (_, b) in zip(frames, frames[1:]) if b[0].startswith("look") and not a[0].startswith("look"))
        self.assertTrue(18 <= blinks <= 60, blinks)   # about every 2-5 s
        self.assertTrue(10 <= looks <= 35, looks)     # about every 4-9 s
        idle_share = sum(1 for _, f in frames if f == ("idle", 0)) / len(frames)
        self.assertGreater(idle_share, 0.55)          # mostly calm, looking at the child

    def test_blink_is_quick_and_complete(self):
        frames = self.run_for(60)
        runs, cur = [], []
        for _, f in frames:
            if f[0] == "blink":
                cur.append(f[1])
            elif cur:
                runs.append(cur)
                cur = []
        self.assertTrue(runs)
        for r in runs:
            self.assertLessEqual(len(r) * 0.02, 0.4)
            self.assertIn(3, r)  # eyes actually close (frame 4 of 7)

    def test_no_blink_in_the_middle_of_a_glance(self):
        frames = self.run_for(120, seed=7)
        for (_, a), (_, b) in zip(frames, frames[1:]):
            if a[0] in ("look_left", "look_right") and b[0] == "blink":
                self.assertEqual(a[1], 0)  # came back through the halfway frame

    def test_frame_rate_does_not_change_the_plan(self):
        fast = dict((round(t, 2), f) for t, f in self.run_for(30, seed=3, step=0.01))
        slow = self.run_for(30, seed=3, step=0.1)
        same = sum(1 for t, f in slow if fast.get(round(t, 2)) == f)
        self.assertGreater(same / len(slow), 0.95)

    def test_faces_redraw_when_drawings_change(self):
        faces = _load("juno_faces3", "src/gigi/activities/juno/common/faces.py")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(len(faces.ensure_faces(Path(d))), 45)
            self.assertEqual(faces.ensure_faces(Path(d)), [])
            (Path(d) / "juno_faces.version").write_text("1")  # frames from an older design
            self.assertEqual(len(faces.ensure_faces(Path(d))), 45)

    def test_adapter_draws_only_when_the_eyes_change(self):
        class Face:
            show_face = True
            character = {"images": {"Eyes": {"idle": {"1": 0}, "blink": {str(i): 0 for i in range(1, 8)},
                                             "look_left": {"12": 0, "13": 0}, "look_right": {"10": 0, "11": 0},
                                             "look_up": {"14": 0}, "look_down": {"15": 0}}}}

            def __init__(self):
                self.shown = []

            def set_face(self, parts):
                return parts["Eyes"]

            def display_face(self, img):
                self.shown.append(img)

        sys.modules.setdefault("gigi.activities.juno.common.idle", idlemod)
        a = juno.GigiAdapter.__new__(juno.GigiAdapter)
        a.gigi = type("G", (), {"face": Face()})()
        a.idle_eyes_on, a._eyes, a._eyes_last = True, None, None
        from unittest import mock
        t = [1000.0]
        with mock.patch.object(juno.time, "monotonic", lambda: t[0]):
            for _ in range(3000):  # 60 s of ticks
                a._eyes_tick()
                t[0] += 0.02
            shown = a.gigi.face.shown
            self.assertEqual(shown[0], ("idle", "1"))
            self.assertIn(("blink", "4"), shown)  # eyes fully closed mid-blink
            self.assertTrue(any(e[0].startswith("look") for e in shown))
            self.assertTrue(all(x != y for x, y in zip(shown, shown[1:])))  # redraw only on change
            self.assertLess(len(shown), 3000 * 0.4)
            n = len(shown)
            a.gigi.face.show_face = False  # picker / celebration on screen: hands off
            for _ in range(200):
                a._eyes_tick()
                t[0] += 0.02
            self.assertEqual(len(shown), n)
