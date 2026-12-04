"""Juno's pup, cat and bear faces, drawn in code (no image files to copy).

Gigi animates a face from 15 full-screen frames (1280x720). Each frame is cut
into three horizontal bands: eyes (top 41%), nose (41-65%) and mouth (bottom
35%). Bands from different frames are combined:

    frame 1        idle (eyes open, mouth closed)
    frames 1-7     blink: eyes open -> closed -> open
    frames 1-4     talk: four mouth shapes
    frames 8-9     smile
    frames 10-11   look right, 12-13 look left, 14 look up, 15 look down

Anything outside the eyes and mouth (ears, nose, muzzle, whiskers) is drawn
identically in every frame, so mixing bands never shows a seam.

This folder is named ``common`` so the daemon does not list it as an activity.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, Tuple

W, H = 1280, 720
S = 2  # draw at 2x, then downsample for smooth edges

EYES_BAND = (0.0, 0.41)
NOSE_BAND = (0.41, 0.65)
MOUTH_BAND = (0.65, 1.0)

ANIMALS = ("pup", "cat", "bear")

PALETTES: Dict[str, Dict[str, Tuple[int, int, int]]] = {
    "pup": {"bg": (238, 196, 142), "ear": (150, 96, 58), "ear_in": (150, 96, 58), "muzzle": (250, 236, 214),
            "nose": (45, 35, 35), "eye": (40, 32, 32), "mouth": (70, 40, 40), "tongue": (240, 120, 130), "cheek": (246, 160, 150)},
    "cat": {"bg": (246, 176, 102), "ear": (246, 176, 102), "ear_in": (250, 190, 196), "muzzle": (252, 232, 206),
            "nose": (236, 120, 140), "eye": (40, 50, 40), "mouth": (80, 45, 45), "tongue": (240, 120, 130), "cheek": (250, 150, 150)},
    "bear": {"bg": (176, 124, 86), "ear": (150, 102, 68), "ear_in": (222, 184, 146), "muzzle": (230, 196, 158),
             "nose": (60, 40, 32), "eye": (35, 26, 22), "mouth": (70, 40, 34), "tongue": (236, 118, 126), "cheek": (214, 128, 112)},
}

# Eye openness per blink frame (1..7) and pupil offsets for looking.
BLINK = {1: 1.0, 2: 0.7, 3: 0.35, 4: 0.06, 5: 0.35, 6: 0.7, 7: 1.0}
# Frames 10/12 are the halfway point of a glance, 11/13 the full glance.
LOOK = {10: (38, 0), 11: (72, 0), 12: (-38, 0), 13: (-72, 0), 14: (0, -34), 15: (0, 18)}
FACE_VERSION = "2"  # bump when the drawings change so robots redraw their frames
# Mouth shape per frame: talk 1..4, smile 8..9, everything else closed.
MOUTH = {1: "closed", 2: "small", 3: "medium", 4: "wide", 8: "smile", 9: "smile_big"}

EYE_Y, EYE_DX = 196, 215      # eye centre height and distance from the middle
EYE_RX, EYE_RY = 62, 74
NOSE_Y = 360
MOUTH_Y = 500                 # top of the mouth area (mouth band starts at 468)


def _s(v: float) -> int:
    return int(round(v * S))


def _ellipse(d, cx, cy, rx, ry, fill):
    d.ellipse([_s(cx - rx), _s(cy - ry), _s(cx + rx), _s(cy + ry)], fill=fill)


def _draw_static(d, animal: str, p: Dict[str, Tuple[int, int, int]]) -> None:
    """Everything that never moves: ears, muzzle, nose, cheeks, whiskers."""
    cx = W / 2
    if animal == "pup":
        # floppy ears hanging down the sides
        for side in (-1, 1):
            ex = cx + side * 560
            d.ellipse([_s(ex - 120), _s(-40), _s(ex + 120), _s(420)], fill=p["ear"])
    elif animal == "cat":
        for side in (-1, 1):
            bx = cx + side * 400
            d.polygon([(_s(bx - 150), _s(110)), (_s(bx + 150 * side * 0.1), _s(-30)), (_s(bx + 150), _s(110))], fill=p["ear"])
            d.polygon([(_s(bx - 95), _s(100)), (_s(bx + 95 * side * 0.1), _s(5)), (_s(bx + 95), _s(100))], fill=p["ear_in"])
    elif animal == "bear":
        for side in (-1, 1):
            ex = cx + side * 450
            _ellipse(d, ex, 30, 120, 120, p["ear"])
            _ellipse(d, ex, 34, 70, 70, p["ear_in"])

    # muzzle (spans nose and mouth bands; identical in every frame)
    _ellipse(d, cx, 470, 250, 210, p["muzzle"])

    # cheeks
    for side in (-1, 1):
        _ellipse(d, cx + side * 330, 410, 60, 34, p["cheek"])

    # nose
    if animal == "cat":
        d.polygon([(_s(cx - 34), _s(NOSE_Y - 18)), (_s(cx + 34), _s(NOSE_Y - 18)), (_s(cx), _s(NOSE_Y + 18))], fill=p["nose"])
    else:
        _ellipse(d, cx, NOSE_Y, 58 if animal == "pup" else 50, 38 if animal == "pup" else 34, p["nose"])
        _ellipse(d, cx - 16, NOSE_Y - 12, 14, 8, (255, 255, 255))

    # line from nose down to the mouth area (stays above the mouth band)
    d.line([_s(cx), _s(NOSE_Y + 18), _s(cx), _s(450)], fill=p["mouth"], width=_s(7))

    if animal == "cat":
        for side in (-1, 1):
            for k, dy in enumerate((-22, 0, 22)):
                x0 = cx + side * 150
                x1 = cx + side * 330
                d.line([_s(x0), _s(NOSE_Y + 40 + dy), _s(x1), _s(NOSE_Y + 30 + dy * 1.6)], fill=(90, 60, 50), width=_s(5))


def _draw_eyes(d, p, openness: float, look: Tuple[int, int]) -> None:
    cx = W / 2
    lx, ly = look
    for side in (-1, 1):
        ex, ey = cx + side * EYE_DX + lx, EYE_Y + ly
        if openness < 0.15:
            # closed: a gentle curved lid line
            d.arc([_s(ex - EYE_RX), _s(ey - 30), _s(ex + EYE_RX), _s(ey + 30)], start=10, end=170,
                  fill=p["eye"], width=_s(10))
            continue
        ry = EYE_RY * openness
        _ellipse(d, ex, ey, EYE_RX, ry, p["eye"])
        if openness > 0.5:
            # Shines are reflections of the room light, so they lag behind the
            # eye a little; that makes the direction of a glance easy to read.
            hx, hy = -lx * 0.35, -ly * 0.35
            _ellipse(d, ex - 20 + hx, ey - ry * 0.4 + hy, 18, 18, (255, 255, 255))
            _ellipse(d, ex + 18 + hx, ey + ry * 0.3 + hy, 8, 8, (255, 255, 255))


def _draw_mouth(d, p, shape: str) -> None:
    cx = W / 2
    y = MOUTH_Y
    if shape == "closed":
        for side in (-1, 1):
            d.arc([_s(cx + (side - 1) * 55 + (0 if side < 0 else 0)), _s(y - 60), _s(cx + (side + 1) * 55), _s(y + 40)],
                  start=20, end=160, fill=p["mouth"], width=_s(8))
        return
    sizes = {"small": (44, 34), "medium": (60, 60), "wide": (76, 92), "smile": (110, 60), "smile_big": (130, 84)}
    rx, ry = sizes[shape]
    top = y - 8
    if shape.startswith("smile"):
        # open grin: flat top, round bottom
        d.chord([_s(cx - rx), _s(top - ry), _s(cx + rx), _s(top + ry)], start=0, end=180, fill=p["mouth"])
        _ellipse(d, cx, top + ry * 0.62, rx * 0.45, ry * 0.28, p["tongue"])
    else:
        _ellipse(d, cx, top + ry, rx, ry, p["mouth"])
        if shape in ("medium", "wide"):
            _ellipse(d, cx, top + ry * 1.55, rx * 0.6, ry * 0.38, p["tongue"])


def draw_frame(animal: str, frame: int):
    """Return one 1280x720 RGB frame for ``animal``."""
    from PIL import Image, ImageDraw  # robot has Pillow (Gigi's face code uses it)

    p = PALETTES[animal]
    img = Image.new("RGB", (W * S, H * S), p["bg"])
    d = ImageDraw.Draw(img)
    _draw_static(d, animal, p)
    _draw_eyes(d, p, BLINK.get(frame, 1.0), LOOK.get(frame, (0, 0)))
    _draw_mouth(d, p, MOUTH.get(frame, "closed"))
    return img.resize((W, H), Image.LANCZOS)


def base_name(animal: str) -> str:
    return f"juno_{animal} face."


def ensure_faces(face_dir: Path, force: bool = False) -> list[str]:
    """Write any missing frames into Gigi's face folder. Returns files written."""
    face_dir = Path(face_dir)
    face_dir.mkdir(parents=True, exist_ok=True)
    stamp = face_dir / "juno_faces.version"
    try:
        if stamp.read_text().strip() != FACE_VERSION:
            force = True
    except OSError:
        force = True  # first start, or frames from before versioning
    written = []
    for animal in ANIMALS:
        for frame in range(1, 16):
            path = face_dir / f"{base_name(animal)}{frame:03}.png"
            if force or not path.exists():
                draw_frame(animal, frame).save(path)
                written.append(path.name)
    try:
        stamp.write_text(FACE_VERSION)
    except OSError:
        pass
    return written


def character_entry(animal: str) -> Dict[str, Any]:
    """A Gigi character template (same layout as the built-in 'fuzzy')."""
    return {
        "name": f"juno_{animal}",
        "base_image_name": base_name(animal),
        "part_slices": {"Eyes": list(EYES_BAND), "Nose": list(NOSE_BAND), "Mouth": list(MOUTH_BAND)},
        "part_sequence": {
            "Eyes": [
                ("idle", [1]),
                ("blink", list(range(1, 8))),
                ("look_right", [10, 11]),
                ("look_left", [12, 13]),
                ("look_down", [15]),
                ("look_up", [14]),
            ],
            "Mouth": [("idle", [1]), ("talk", list(range(1, 5))), ("smile", [8, 9])],
            "Nose": [("idle", [1])],
        },
    }


def register_characters(table: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Add juno_pup, juno_cat and juno_bear to Gigi's shared character table."""
    if table is None:
        from gigi.expression.face_definitions import CHARACTERS as table
    for animal in ANIMALS:
        table[f"juno_{animal}"] = character_entry(animal)
    return table
