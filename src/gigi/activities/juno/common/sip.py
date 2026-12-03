"""Sip check: did a hand (with a cup or pill) reach the child's mouth?

Works with a low-quality camera because it only needs rough shapes: where the
face is, and where the hand's fingertips are. MediaPipe (already used by Gigi's
vision code) gives both.

The decision is plain geometry in ``SipTracker`` so it can be tested without a
camera:
  * the mouth zone is the lower part of the face box, stretched a little
    below the chin and to the sides (a cup covers the chin);
  * a "sip" is a hand point inside that zone for at least ``hold_s`` seconds
    (a quick wave past the face doesn't count);
  * while drinking, the cup often hides the face, so the last face box is kept
    for ``face_memory_s`` seconds.

This shows the routine happened (hand to mouth). It cannot prove the medicine
was swallowed; the Parent View's medicine count covers that gap.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Sequence, Tuple

Box = Tuple[float, float, float, float]  # x0, y0, x1, y1 in 0..1 image coordinates
Point = Tuple[float, float]


@dataclass
class SipTracker:
    hold_s: float = 0.8
    face_memory_s: float = 2.0
    gap_s: float = 0.4  # a brief miss (blur, one bad frame) doesn't reset the hold

    def __post_init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.face: Optional[Box] = None
        self.face_t = -1e9
        self.since: Optional[float] = None
        self.last_hit = -1e9
        self.seen = False

    @staticmethod
    def mouth_zone(face: Box) -> Box:
        x0, y0, x1, y1 = face
        w, h = x1 - x0, y1 - y0
        return (x0 - 0.25 * w, y0 + 0.5 * h, x1 + 0.25 * w, y1 + 0.45 * h)

    @staticmethod
    def inside(p: Point, box: Box) -> bool:
        return box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]

    def update(self, t: float, face: Optional[Box], hand_points: Iterable[Point]) -> bool:
        """Feed one camera frame. Returns True once a sip has been seen."""
        if self.seen:
            return True
        if face is not None:
            self.face, self.face_t = face, t
        if self.face is None or t - self.face_t > self.face_memory_s:
            self.since = None
            return False
        zone = self.mouth_zone(self.face)
        hit = any(self.inside(p, zone) for p in hand_points)
        if hit:
            self.last_hit = t
            if self.since is None:
                self.since = t
            if t - self.since >= self.hold_s:
                self.seen = True
        elif self.since is not None and t - self.last_hit > self.gap_s:
            self.since = None
        return self.seen


class SipWatcher:
    """Runs MediaPipe on camera frames in a thread and feeds a SipTracker.

    ``get_frame`` returns the latest BGR frame (or None). Uses MediaPipe's face
    detection and hand landmarks; if MediaPipe can't start, ``start`` returns
    False and Juno falls back to voice confirmation.
    """

    FINGER_POINTS = (0, 4, 8, 12)  # wrist, thumb tip, index tip, middle tip

    def __init__(self, get_frame: Callable[[], object], fps: float = 8.0):
        self.get_frame = get_frame
        self.period = 1.0 / fps
        self.tracker = SipTracker()
        self.error: Optional[str] = None
        self.frames = 0
        self.best_frame = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> bool:
        try:
            import cv2  # noqa: F401
            import mediapipe as mp
            self._hands = mp.solutions.hands.Hands(max_num_hands=2, model_complexity=0,
                                                   min_detection_confidence=0.4, min_tracking_confidence=0.4)
            self._faces = mp.solutions.face_detection.FaceDetection(model_selection=0, min_detection_confidence=0.4)
        except Exception as e:
            self.error = f"MediaPipe not available: {e}"
            return False
        self.tracker.reset()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="juno-sip")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        for m in ("_hands", "_faces"):
            try:
                getattr(self, m).close()
            except Exception:
                pass

    @property
    def seen(self) -> bool:
        return self.tracker.seen

    def _run(self) -> None:
        import cv2
        while not self._stop.is_set():
            t0 = time.monotonic()
            frame = self.get_frame()
            if frame is not None:
                try:
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    face = None
                    fr = self._faces.process(rgb)
                    if fr.detections:
                        b = max(fr.detections, key=lambda d: d.score[0]).location_data.relative_bounding_box
                        face = (b.xmin, b.ymin, b.xmin + b.width, b.ymin + b.height)
                    pts: Sequence[Point] = []
                    hr = self._hands.process(rgb)
                    if hr.multi_hand_landmarks:
                        pts = [(lm.landmark[i].x, lm.landmark[i].y)
                               for lm in hr.multi_hand_landmarks for i in self.FINGER_POINTS]
                    self.frames += 1
                    if self.tracker.update(t0, face, pts) and self.best_frame is None:
                        self.best_frame = frame.copy()  # the moment of the sip (for photo mode)
                except Exception as e:
                    self.error = f"sip check error: {e}"
            self._stop.wait(max(0.0, self.period - (time.monotonic() - t0)))
