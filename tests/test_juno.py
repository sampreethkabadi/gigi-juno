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
import time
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
        self.assertEqual(c("okay"), "now")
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
        # Words that are not "done" must never confirm a dose.
        brain, robot, _, _, _ = make(["now", "yes", "okay", "banana", "I don't know", "later", "no"] * 5)
        entry = brain.run_dose("morning")
        self.assertEqual(entry["result"], "not_confirmed")

    def test_photo_mode_takes_one_photo(self):
        brain, robot, _, events, _ = make(["now", "done"], config={"mode": "photo"})
        entry = brain.run_dose("morning")
        self.assertEqual(robot.photos, 1)
        self.assertEqual(entry["mode"], "photo")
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
            self.assertIn(juno.LINES["celebrate_n"].format(n=3), robot.said)

    def test_second_dose_same_day_does_not_double_count(self):
        with tempfile.TemporaryDirectory() as d:
            make(["now", "done"], store_dir=d)[0].run_dose("morning")
            brain, robot, store, _, _ = make(["now", "done"], store_dir=d)
            brain.run_dose("bedtime")
            self.assertEqual(store.streak, 1)
            self.assertIn(juno.LINES["celebrate_same_day"], robot.said)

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
        self.assertEqual(events[1]["type"], "config")
        self.assertEqual(states(events)[0], "waiting_window")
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
        self.assertEqual(events[0], {"type": "ready"})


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
        self.assertEqual(q.get(timeout=2), {"action": "input", "word": "done"})


if __name__ == "__main__":
    unittest.main()
