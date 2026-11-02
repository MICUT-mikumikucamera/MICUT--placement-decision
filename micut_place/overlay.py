"""서기 후보 디버그 오버레이. 원본 image.jpg 좌표계 그대로 (범례는 오른쪽 여백)."""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from micut_inspect.overlay import LEGEND_W, _font, _legend, _text_box, candidates_layer
from micut_inspect.scene import Scene

from .manifest import box_corners_world
from .stand import StandContext

COL = {"eligible_in": (60, 230, 90), "eligible_maybe": (255, 210, 40), "rejected": (230, 60, 60),
       "outside": (120, 120, 120), "box": (0, 230, 255), "support": (255, 255, 255)}
# 메시 정점 깊이 분류: 관측면 앞(빈 공간) / 관측면 뒤(가려짐) / 관측면과 접함
_VCOL = {"free": (0, 255, 255, 150), "hidden": (255, 60, 220, 200), "surface": (255, 255, 0, 220)}
# box_corners_world 의 product(x, y, z) 순서에서 한 축만 다른 꼭짓점 쌍 = 모서리
_EDGES = [(i, j) for i in range(8) for j in range(i + 1, 8) if bin(i ^ j).count("1") == 1]


def _cand_color(c):
    if c["status"] == "eligible":
        fb = c["checks"].get("framing_mesh", c["checks"]["framing_box"])
        return COL["eligible_in"] if fb["status"] in ("guaranteed_in_frame", "in_frame") else COL["eligible_maybe"]
    return COL["outside"] if "OUTSIDE_IMAGE" in c["reasons"] else COL["rejected"]


def draw_box(draw, ctx: StandContext, c: dict, color, label=None):
    a = np.array(c["anchor_world_m"])
    f = np.array(c["facing_direction_world"])
    if ctx.shape is not None:
        cls, _, vuv = ctx.vertex_classes(a, f)
        for k in range(0, len(cls), 5):
            if cls[k] in _VCOL and np.all(np.isfinite(vuv[k])):
                u, v = vuv[k]
                draw.point((u, v), fill=_VCOL[cls[k]])
    uv = ctx.project(box_corners_world(ctx.model, a, f))
    for i, j in _EDGES:
        if np.all(np.isfinite(uv[[i, j]])):
            draw.line([tuple(uv[i]), tuple(uv[j])], fill=color, width=2)
    au, av = ctx.project(a)
    draw.ellipse([au - 6, av - 6, au + 6, av + 6], outline=(0, 0, 0), width=4)
    draw.ellipse([au - 6, av - 6, au + 6, av + 6], outline=color, width=2)
    # 화살표: 바라보는 방향 (look_at_camera)
    tip = ctx.project(a + 0.25 * f)
    if np.all(np.isfinite(tip)):
        draw.line([(au, av), tuple(tip)], fill=color, width=3)
    if label:
        w, h = ctx.scene.size
        _text_box(draw, (au + 10, av + 10), label, _font(13), bounds=(w, h))


def render_stand_overlay(ctx: StandContext, candidates: list[dict], highlight: dict | None,
                         title: str, notes: list[str]) -> Image.Image:
    sc: Scene = ctx.scene
    w, h = sc.size
    img = Image.new("RGB", (w + LEGEND_W, h))
    base = candidates_layer(sc)
    img.paste(Image.fromarray(base), (0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    for c in candidates:
        if "anchor_image_coord" not in c:
            continue
        u, v = c["anchor_image_coord"]
        if not (0 <= u < w and 0 <= v < h):
            continue
        r = 4 if c["status"] == "eligible" else 2
        draw.ellipse([u - r, v - r, u + r, v + r], fill=_cand_color(c), outline=(0, 0, 0))
    if highlight is not None and "facing_direction_world" in highlight:
        what = "mesh" if "framing_mesh" in highlight["checks"] else "box"
        fb = highlight["checks"]["framing_" + what]
        lab = (f"{highlight['id']}\n{highlight['status']} {','.join(highlight['reasons'])}\n"
               f"{what}: {fb['status']}  overflow {fb.get('overflow_px', '?')}px\n"
               f"anchor world {highlight['anchor_world_m']}")
        draw_box(draw, ctx, highlight, COL["box"], lab)
    counts = {k: 0 for k in ("eligible_in", "eligible_maybe", "rejected")}
    for c in candidates:
        key = [k for k, v in COL.items() if v == _cand_color(c)][0]
        if key in counts:
            counts[key] += 1
    entries = [(COL["eligible_in"], f"eligible, box in frame  {counts['eligible_in']}"),
               (COL["eligible_maybe"], f"eligible, possibly cropped  {counts['eligible_maybe']}"),
               (COL["rejected"], f"rejected  {counts['rejected']}"),
               (COL["box"], "appearance box (approx)")]
    if ctx.shape is not None:
        entries += [(_VCOL["free"][:3], "mesh pt in observed free space"),
                    (_VCOL["hidden"][:3], "mesh pt behind real surface"),
                    (_VCOL["surface"][:3], "mesh pt on real surface")]
    _legend(img, sc, title, entries, notes)
    return img
