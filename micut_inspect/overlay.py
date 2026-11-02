"""디버그 오버레이 렌더링 (Pillow).

모든 출력 이미지는 image.jpg 와 같은 해상도·좌표계로 왼쪽 위 (0,0)에 원본을 그대로 두고,
범례는 오른쪽 여백에만 그린다. 따라서 출력 PNG 의 픽셀 (u, v) == 원본 픽셀 (u, v).
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .query import candidate_summary, object_anchors
from .scene import Scene

OBJECT_COLORS = [(66, 135, 245), (245, 130, 48), (60, 180, 75), (145, 30, 180),
                 (70, 240, 240), (240, 50, 230), (210, 245, 60), (0, 128, 128)]
CANDIDATE_COLORS = {"floor": (60, 220, 90)}
SEAT_COLORS = [(255, 225, 25), (0, 200, 255), (255, 80, 200), (170, 110, 255)]
FLOOR_TABLE_COLOR = (255, 40, 40)
FLOOR_UNCLS_COLOR = (255, 0, 255)
UNCLS_COLOR = (90, 90, 90)
PICK_COLOR = (255, 255, 255)
LEGEND_W = 300


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def object_color(scene: Scene, obj_id: int):
    if obj_id == 0:
        return UNCLS_COLOR
    order = sorted(scene.objects)
    return OBJECT_COLORS[order.index(obj_id) % len(OBJECT_COLORS)]


def candidate_color(scene: Scene, cand_id: int):
    c = scene.candidates[cand_id]
    if c.kind == "floor":
        return CANDIDATE_COLORS["floor"]
    seats = sorted(i for i, x in scene.candidates.items() if x.kind == "seat")
    return SEAT_COLORS[seats.index(cand_id) % len(SEAT_COLORS)]


def _boundary(m: np.ndarray) -> np.ndarray:
    inner = m.copy()
    inner[1:, :] &= m[:-1, :]
    inner[:-1, :] &= m[1:, :]
    inner[:, 1:] &= m[:, :-1]
    inner[:, :-1] &= m[:, 1:]
    return m & ~inner


def _stripes(shape, period=6) -> np.ndarray:
    v, u = np.indices(shape)
    return ((u + v) // (period // 2)) % 2 == 0


def _blend(base: np.ndarray, mask: np.ndarray, color, alpha: float):
    base[mask] = (base[mask] * (1 - alpha) + np.asarray(color) * alpha).astype(np.uint8)


def objects_layer(scene: Scene) -> np.ndarray:
    img = scene.image.copy()
    for i in [0, *sorted(scene.objects)]:
        m = scene.objects_mask == i
        _blend(img, m, object_color(scene, i), 0.45)
        img[_boundary(m)] = object_color(scene, i)
    return img


def candidates_layer(scene: Scene) -> np.ndarray:
    img = (scene.image * 0.6).astype(np.uint8)  # 후보가 잘 보이도록 배경을 어둡게
    for cid in sorted(scene.candidates):
        m = scene.cand_mask == cid
        _blend(img, m, candidate_color(scene, cid), 0.45)
        img[_boundary(m)] = candidate_color(scene, cid)
    floor_c = [i for i, c in scene.candidates.items() if c.kind == "floor"]
    if floor_c:
        fm = scene.cand_mask == floor_c[0]
        stripes = _stripes(fm.shape)
        table_id = scene.object_id("table")
        if table_id is not None:
            img[fm & (scene.objects_mask == table_id) & stripes] = FLOOR_TABLE_COLOR
        img[fm & (scene.objects_mask == 0) & stripes] = FLOOR_UNCLS_COLOR
    return img


def _text_box(draw: ImageDraw.ImageDraw, xy, text, font, fg=(255, 255, 255), bg=(0, 0, 0, 190), bounds=None):
    x, y = xy
    l, t, r, b = draw.multiline_textbbox((0, 0), text, font=font, spacing=2)
    tw, th = r - l + 8, b - t + 6
    if bounds:
        x = min(max(x, 0), bounds[0] - tw)
        y = min(max(y, 0), bounds[1] - th)
    draw.rectangle([x, y, x + tw, y + th], fill=bg)
    draw.multiline_text((x + 4 - l, y + 3 - t), text, font=font, fill=fg, spacing=2)


def _cross(draw, u, v, color, r=7, width=2):
    draw.line([u - r, v - r, u + r, v + r], fill=color, width=width)
    draw.line([u - r, v + r, u + r, v - r], fill=color, width=width)


def pick_text(q: dict) -> str:
    u, v = q["pixel_index"]
    if q["status"] == "OUTSIDE_IMAGE":
        return f"({u},{v}) OUTSIDE_IMAGE"
    lines = [f"px ({u},{v})  arr{q['array_access']}",
             f"obj {q['object']['id']}:{q['object']['label']}  cand {q['candidate']['id']}:{q['candidate']['label']}",
             f"depth z={q['depth_m']:.4f} m" + (f"  png={q['depth_mm_png']}mm" if "depth_mm_png" in q else "")]
    if q["status"] == "ok":
        X, Y, Z = q["world_m"]
        lines.append(f"world X={X:+.3f} Y={Y:+.3f} Z={Z:+.3f} m")
    else:
        lines.append(q["status"])
    return "\n".join(lines)


def draw_picks(img: Image.Image, scene: Scene, picks: list[dict]):
    draw = ImageDraw.Draw(img, "RGBA")
    font = _font(13)
    w, h = scene.size
    for n, q in enumerate(picks, 1):
        if q["status"] == "OUTSIDE_IMAGE":
            continue
        cu, cv = q["image_coord_center"]
        draw.line([cu - 12, cv, cu + 12, cv], fill=(0, 0, 0), width=3)
        draw.line([cu, cv - 12, cu, cv + 12], fill=(0, 0, 0), width=3)
        draw.line([cu - 12, cv, cu + 12, cv], fill=PICK_COLOR, width=1)
        draw.line([cu, cv - 12, cu, cv + 12], fill=PICK_COLOR, width=1)
        _text_box(draw, (cu + 10, cv + 10), f"#{n} " + pick_text(q), font, bounds=(w, h))


def _legend(img: Image.Image, scene: Scene, title: str, entries: list[tuple], notes: list[str]):
    w, h = scene.size
    draw = ImageDraw.Draw(img)
    draw.rectangle([w, 0, w + LEGEND_W, h], fill=(24, 24, 24))
    f, fb = _font(13), _font(16)
    y = 10
    draw.text((w + 10, y), title, font=fb, fill=(255, 255, 255))
    y += 28
    for color, label in entries:
        draw.rectangle([w + 10, y + 2, w + 24, y + 14], fill=color)
        draw.text((w + 32, y), label, font=f, fill=(230, 230, 230))
        y += 20
    y += 10
    for line in notes:
        draw.text((w + 10, y), line, font=f, fill=(180, 180, 180))
        y += 18


def render_objects(scene: Scene, picks: list[dict] | None = None, legend=True) -> Image.Image:
    w, h = scene.size
    img = Image.new("RGB", (w + (LEGEND_W if legend else 0), h))
    img.paste(Image.fromarray(objects_layer(scene)), (0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    font = _font(15)
    for oid, (u, v) in object_anchors(scene).items():
        o = scene.objects[oid]
        _text_box(draw, (u - 30, v - 10), f"obj {oid}: {o['label']}\nscore {o.get('score', '?')}", font,
                  bg=(*object_color(scene, oid), 210), fg=(0, 0, 0), bounds=(w, h))
    if picks:
        draw_picks(img, scene, picks)
    if legend:
        areas = {i: int((scene.objects_mask == i).sum()) for i in [0, *scene.objects]}
        entries = [(object_color(scene, 0), f"0 unclassified  {areas[0]}px")]
        entries += [(object_color(scene, i), f"{i} {scene.objects[i]['label']}  {areas[i]}px") for i in sorted(scene.objects)]
        _legend(img, scene, "Objects (masks.png)", entries,
                ["value = object ID (per photo)", "score = detection score,", "  not depth/contact reliability"])
    return img


def render_candidates(scene: Scene, picks: list[dict] | None = None, legend=True) -> Image.Image:
    w, h = scene.size
    img = Image.new("RGB", (w + (LEGEND_W if legend else 0), h))
    img.paste(Image.fromarray(candidates_layer(scene)), (0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    font = _font(15)
    summary = candidate_summary(scene)
    for row in summary:
        cid = row["id"]
        color = candidate_color(scene, cid)
        if row.get("label_anchor_px"):
            u, v = row["label_anchor_px"]
            txt = f"cand {cid}: {scene.candidate_label(cid)}"
            if "height_m" in scene.candidates[cid].meta:
                txt += f"\nh={scene.candidates[cid].meta['height_m']:.3f} m"
            _text_box(draw, (u - 40, v + 14), txt, font, bg=(*color, 220), fg=(0, 0, 0), bounds=(w, h))
        pc = row.get("pixel_centroid")
        if pc:  # 픽셀 무게중심: 속이 빈 마름모 (월드 중심이 아님)
            u, v = pc
            draw.polygon([(u, v - 7), (u + 7, v), (u, v + 7), (u - 7, v)], outline=(0, 0, 0), width=4)
            draw.polygon([(u, v - 7), (u + 7, v), (u, v + 7), (u - 7, v)], outline=color, width=2)
        proj = row.get("center_world_projected")
        if proj and proj["pixel_index"] is not None:  # JSON center_world 재투영: X
            u, v = proj["image_coord"]
            _cross(draw, u, v, (0, 0, 0), r=9, width=5)
            _cross(draw, u, v, color, r=8, width=2)
    if picks:
        draw_picks(img, scene, picks)
    if legend:
        entries = [(candidate_color(scene, r["id"]), f"{r['id']} {scene.candidate_label(r['id'])}  {r['pixel_area']}px")
                   for r in summary]
        floor_row = next((r for r in summary if r["kind"] == "floor"), None)
        if floor_row:
            ov = floor_row["object_overlap_px"]
            entries.append((FLOOR_TABLE_COLOR, f"floor cand & table  {ov.get('table', 0)}px"))
            entries.append((FLOOR_UNCLS_COLOR, f"floor cand & unclass.  {ov.get('unclassified', 0)}px"))
        _legend(img, scene, "Candidates (candidates.png)", entries,
                ["value = candidate ID", "  (separate from object ID)", "",
                 "X  = JSON center_world reprojected", "<> = mask pixel centroid", "     (not a world center)",
                 "stripes = floor cand on table", "          / unclassified pixels"])
    return img
