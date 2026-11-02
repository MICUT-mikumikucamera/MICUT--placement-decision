"""픽셀 질의와 후보 요약 통계."""
from __future__ import annotations

import numpy as np

from . import coords as C
from .scene import Scene


def query_pixel(scene: Scene, u_idx: int, v_idx: int) -> dict:
    """픽셀 인덱스 (u_idx, v_idx) 에서 코드가 실제로 읽는 값을 모두 반환한다.

    status: "ok" | "OUTSIDE_IMAGE" | "INVALID_DEPTH_PIXEL". 범위 밖 좌표를 clamp 하지 않는다.
    """
    w, h = scene.size
    out: dict = {"pixel_index": [int(u_idx), int(v_idx)], "array_access": f"[{int(v_idx)}, {int(u_idx)}]"}
    if not (0 <= u_idx < w and 0 <= v_idx < h):
        out["status"] = "OUTSIDE_IMAGE"
        return out

    u, v = C.index_to_image(u_idx, v_idx)
    obj_id = int(scene.objects_mask[v_idx, u_idx])
    cand_id = int(scene.cand_mask[v_idx, u_idx])
    out.update({
        "image_coord_center": [u, v],
        "rgb": scene.image[v_idx, u_idx].tolist(),
        "object": {"id": obj_id, "label": scene.object_label(obj_id)},
        "candidate": {"id": cand_id, "label": scene.candidate_label(cand_id)},
    })
    if scene.depth_mm is not None:
        out["depth_mm_png"] = int(scene.depth_mm[v_idx, u_idx])

    z = float(scene.depth[v_idx, u_idx])
    out["depth_m"] = z
    if not scene.depth_valid[v_idx, u_idx]:
        out["status"] = "INVALID_DEPTH_PIXEL"
        return out

    p_cam = C.image_to_camera(u, v, z, scene.K)
    p_world = C.camera_to_world(p_cam, scene.R, scene.t)
    # 왕복 검사: world → camera → image → index 가 입력 픽셀로 돌아와야 한다
    back = C.camera_to_image(C.world_to_camera(p_world, scene.R, scene.t), scene.K)
    back_idx = C.image_to_index(*back)
    out.update({
        "status": "ok",
        "camera_m": p_cam.round(4).tolist(),
        "euclid_dist_m": round(float(np.linalg.norm(p_cam)), 4),
        "world_m": p_world.round(4).tolist(),
        "roundtrip": {"image_coord": back.round(4).tolist(), "pixel_index": list(back_idx),
                      "ok": tuple(back_idx) == (u_idx, v_idx)},
    })
    return out


def object_anchors(scene: Scene) -> dict[int, tuple[int, int]]:
    """라벨을 찍을 위치: 마스크 무게중심에 가장 가까운 마스크 내부 픽셀 (u_idx, v_idx)."""
    return _anchors(scene.objects_mask, [i for i in scene.objects])


def _erode(m: np.ndarray) -> np.ndarray:
    e = m.copy()
    e[1:, :] &= m[:-1, :]
    e[:-1, :] &= m[1:, :]
    e[:, 1:] &= m[:, :-1]
    e[:, :-1] &= m[:, 1:]
    e[0, :] = e[-1, :] = e[:, 0] = e[:, -1] = False
    return e


def _anchors(mask: np.ndarray, ids) -> dict[int, tuple[int, int]]:
    """마스크 가장 안쪽(반복 침식 후 마지막으로 남는 영역) 중 무게중심에 가장 가까운 픽셀.
    도넛·U자형 마스크에서도 라벨이 마스크 밖이나 다른 물체 위에 찍히지 않게 한다."""
    out = {}
    for i in ids:
        m = mask == i
        if not m.any():
            continue
        cv, cu = (x.mean() for x in np.nonzero(m))
        while True:
            e = _erode(m)
            if not e.any():
                break
            m = e
        vs, us = np.nonzero(m)
        k = int(np.argmin((us - cu) ** 2 + (vs - cv) ** 2))
        out[i] = (int(us[k]), int(vs[k]))
    return out


def candidate_summary(scene: Scene) -> list[dict]:
    """후보별 실제 마스크 기반 통계와 JSON center_world 재투영 결과."""
    rows = []
    floor_id = scene.object_id("floor")
    anchors = _anchors(scene.cand_mask, list(scene.candidates))
    for cid, c in sorted(scene.candidates.items()):
        m = scene.cand_mask == cid
        vs, us = np.nonzero(m & scene.depth_valid)
        row: dict = {"id": cid, "kind": c.kind, "on_object": c.on_object,
                     "pixel_area": int(m.sum()), "label_anchor_px": anchors.get(cid)}
        if len(us):
            row["pixel_centroid"] = [round(float(us.mean() + 0.5), 1), round(float(vs.mean() + 0.5), 1)]
            p = C.camera_to_world(C.image_to_camera(us + 0.5, vs + 0.5, scene.depth[vs, us], scene.K),
                                  scene.R, scene.t)
            y = p[:, 1]
            row["world_Y_m"] = {"median": round(float(np.median(y)), 4),
                                "p5": round(float(np.percentile(y, 5)), 4),
                                "p95": round(float(np.percentile(y, 95)), 4)}
            if "height_m" in c.meta:
                row["frac_outside_height_pm5cm"] = round(float((np.abs(y - c.meta["height_m"]) > 0.05).mean()), 4)
        # 물체 마스크와의 중첩 (물체 ID 는 label 로 찾음)
        obj_ids, cnt = np.unique(scene.objects_mask[m], return_counts=True)
        row["object_overlap_px"] = {scene.object_label(int(i)): int(n) for i, n in zip(obj_ids, cnt)}
        border = np.zeros_like(m)
        border[:2, :] = border[-2:, :] = border[:, :2] = border[:, -2:] = True
        row["image_border_2px_px"] = int((m & border).sum())
        if c.kind == "floor" and floor_id is not None:
            row["not_floor_object_px"] = int((m & (scene.objects_mask != floor_id)).sum())

        cw = c.meta.get("center_world")
        if cw is not None:
            uv = C.camera_to_image(C.world_to_camera(cw, scene.R, scene.t), scene.K)
            w, h = scene.size
            ui, vi = C.image_to_index(*uv) if np.all(np.isfinite(uv)) else (None, None)
            inside_img = ui is not None and 0 <= ui < w and 0 <= vi < h
            row["center_world"] = cw
            row["center_world_projected"] = {
                "image_coord": uv.round(2).tolist(),
                "pixel_index": [ui, vi] if inside_img else None,
                "inside_candidate_mask": bool(inside_img and scene.cand_mask[vi, ui] == cid),
            }
        rows.append(row)
    return rows
