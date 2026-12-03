"""Juno's screen moments: the face picker and the celebration.

Both produce 1280x720 BGR images for Gigi's screen (``face.display_face``).

* ``picker_image``: the three faces side by side with their names, shown
  while Juno asks "Pup, cat, or bear?", so the child can see the choices.
* ``Celebration``: a short confetti animation with "You did it, <name>!",
  the streak as stars, and the child's photo from the sip moment (camera
  mode) or Juno's big smile (voice mode). The static parts are drawn once
  with Pillow; each frame only adds confetti with OpenCV, so it stays fast on
  the robot.
"""

from __future__ import annotations

import math
import random
from typing import List, Optional, Sequence

W, H = 1280, 720
BG = (255, 247, 235)  # warm cream (RGB)
INK = (60, 45, 70)
ACCENT = (94, 67, 243)
CONFETTI = [(94, 67, 243), (246, 176, 102), (0, 168, 120), (240, 120, 130), (255, 196, 0), (80, 170, 255)]
FONT_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
)


def _font(size: int):
    from PIL import ImageFont
    for p in FONT_PATHS:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)  # Pillow >= 10
    except Exception:
        return ImageFont.load_default()


def _center_text(draw, cx: float, y: float, text: str, size: int, fill=INK) -> None:
    f = _font(size)
    w = draw.textlength(text, font=f)
    draw.text((cx - w / 2, y), text, font=f, fill=fill)


def _fit_size(draw, text: str, max_w: float, start: int, smallest: int = 30) -> int:
    size = start
    while size > smallest and draw.textlength(text, font=_font(size)) > max_w:
        size -= 4
    return size


def _star(draw, cx: float, cy: float, r: float, fill) -> None:
    pts = []
    for i in range(10):
        a = -math.pi / 2 + i * math.pi / 5
        rr = r if i % 2 == 0 else r * 0.45
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    draw.polygon(pts, fill=fill)


def _to_bgr(img):
    import numpy as np
    return np.ascontiguousarray(np.asarray(img.convert("RGB"))[:, :, ::-1])


def picker_image(faces_module, animals: Sequence[str] = ("pup", "cat", "bear")):
    """Three faces side by side with big labels (BGR array)."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    _center_text(d, W / 2, 50, "Which face do you want?", 64)
    tile_w, tile_h, gap = 360, 203, 40
    x0 = (W - (3 * tile_w + 2 * gap)) / 2
    for i, a in enumerate(animals):
        x = int(x0 + i * (tile_w + gap))
        y = 220
        face = faces_module.draw_frame(a, 8).resize((tile_w, tile_h), Image.LANCZOS)
        d.rounded_rectangle([x - 8, y - 8, x + tile_w + 8, y + tile_h + 8], radius=24, fill=(255, 255, 255))
        img.paste(face, (x, y))
        _center_text(d, x + tile_w / 2, y + tile_h + 40, a.capitalize(), 64, fill=ACCENT)
    _center_text(d, W / 2, 640, "Say its name!", 40, fill=(112, 107, 142))
    return _to_bgr(img)


class Celebration:
    """Confetti animation over a still 'You did it!' card."""

    def __init__(self, name: str = "", streak: int = 0, photo_bgr=None, smile_rgb=None,
                 seconds: float = 2.6, fps: float = 15.0, seed: Optional[int] = None):
        from PIL import Image, ImageDraw
        self.fps = fps
        self.n_frames = max(1, int(seconds * fps))
        rnd = random.Random(seed)

        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        title = f"You did it, {name}!" if name else "You did it!"

        if photo_bgr is not None:
            # child's own photo from the sip moment, in a white frame on the left
            ph = Image.fromarray(photo_bgr[:, :, ::-1])
            scale = min(540 / ph.width, 440 / ph.height)  # fill the frame (grow or shrink)
            ph = ph.resize((max(1, int(ph.width * scale)), max(1, int(ph.height * scale))), Image.LANCZOS)
            px, py = 90, (H - ph.height) // 2 + 10
            d.rounded_rectangle([px - 14, py - 14, px + ph.width + 14, py + ph.height + 14], radius=26, fill=(255, 255, 255))
            img.paste(ph, (px, py))
            left = px + ph.width + 14
            cx = left + (W - left) / 2
            avail = W - left - 60
        elif smile_rgb is not None:
            sm = smile_rgb.resize((560, 315))
            img.paste(sm, ((W - 560) // 2, 330))
            cx, avail = W / 2, W - 120
        else:
            cx, avail = W / 2, W - 120

        _center_text(d, cx, 60 if photo_bgr is None else 190, title, _fit_size(d, title, avail, 72))
        if streak > 0:
            n = min(streak, 7)
            r, gap = 34, 84
            sx = cx - (n - 1) * gap / 2
            sy = 185 if photo_bgr is None else 330
            for i in range(n):
                _star(d, sx + i * gap, sy, r, (255, 196, 0))
            label = "1 day in a row!" if streak == 1 else f"{streak} days in a row!"
            _center_text(d, cx, sy + 50, label, 44, fill=(112, 107, 142))
        self.base = _to_bgr(img)

        # confetti: (x, y, vx, vy, size, colour, spin, round?)
        self.parts = []
        for _ in range(140):
            self.parts.append([rnd.uniform(0, W), rnd.uniform(-H, 0), rnd.uniform(-60, 60), rnd.uniform(180, 420),
                               rnd.uniform(8, 16), CONFETTI[rnd.randrange(len(CONFETTI))][::-1],
                               rnd.uniform(0, math.pi), rnd.random() < 0.4])

    def frames(self) -> List:
        return [self.frame(i) for i in range(self.n_frames)]

    def frame(self, i: int):
        import cv2
        import numpy as np
        t = i / self.fps
        out = self.base.copy()
        for x, y, vx, vy, s, col, spin, rnd_ in self.parts:
            px = int(x + vx * t)
            py = int(y + vy * t)
            if not (-20 < py < H + 20):
                continue
            if rnd_:
                cv2.circle(out, (px, py), int(s / 2), col, -1, lineType=cv2.LINE_AA)
            else:
                a = spin + t * 6
                dx, dy = math.cos(a) * s, math.sin(a) * s * 0.45
                pts = np.array([[px - dx, py - dy], [px + dy, py - dx * 0.3], [px + dx, py + dy], [px - dy, py + dx * 0.3]], np.int32)
                cv2.fillConvexPoly(out, pts, col, lineType=cv2.LINE_AA)
        return out
