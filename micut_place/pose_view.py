"""포즈별 화면 정보와 포즈당 위치 다양화 (실험용, 정책 미확정).

포즈별 외형: IK(VRM) 렌더 매니페스트의 `normalized_local_bounds_m`.
- 포즈·IK·머리카락 정리까지 끝난 실제 메시(머리카락·의상·손 포함)를 캐릭터 기준 좌표계(x = 캐릭터 오른쪽
  r=[f_z,0,-f_x], y = 위, z = 정면, 원점 = 기준점)에서 감싼 상자다. 배치 외형 상자(StandModel)와 같은 좌표계.
- pose_ref 파일(뼈 회전값)만으로는 외형이 나오지 않는다. VRM 모델에 포즈를 적용해야 하므로 IK 렌더를 한 번
  돌려(탐색 렌더, tools/probe_pose_bounds.py) 얻는다. 시선(카메라 쪽 고개 돌림)과 머리카락 정리는 위치에 따라
  조금 달라질 수 있어, 탐색 위치에서 얻은 상자를 다른 위치에 쓰는 것은 근사다(렌더 보고서와 비교해 기록).
- 상자가 없으면 포즈별 판정은 unknown. stand_default 상자 결과를 그 포즈의 판정으로 쓰지 않는다.

화면 지표 (렌더 전 예측, 상자 투영 기준):
- full_bbox_px: 화면 밖까지 포함한 상자 투영 bbox. clipped_bbox_px: 화면 안으로 자른 bbox.
- height_ratio_full: full bbox 높이 / 이미지 높이. 상자 ⊇ 메시이므로 실제 메시 bbox 높이의 상한.
- 부위별 가시성: 렌더 전에는 unknown (상자로는 알 수 없음).
- object_bbox_overlap: 자른 bbox 안에서 물체 마스크가 차지하는 비율. 실제 가림(픽셀 가림) 비율이 아니다.
"""
from __future__ import annotations

import copy
import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np

from micut_inspect import coords as C

from .manifest import StandModel
from .stand import box_framing

SCHEMA = "micut.pose_view/0.1 (experiment, not agreed)"
BOUNDS_SCHEMA = "micut.pose_bounds/0.2 (experiment, not agreed)"   # 0.2 = 0.1 + capsules·feet_local·legs
BOUNDS_SCHEMAS = (BOUNDS_SCHEMA, "micut.pose_bounds/0.1 (experiment, not agreed)")
POSE_BOX_METHOD = ("pose-specific appearance box projection (IK render manifest normalized_local_bounds_m from a "
                   "probe render; box contains all mesh vertices)")

# 실험 초기값. 근거가 쌓이기 전에는 확정하지 않는다 (--view-policy JSON 으로 덮어쓰기).
DEFAULT_POLICY = {
    "preferred_height_ratio": [0.40, 0.65],   # 선호 구간 기록용. 구간 밖이라고 탈락시키지 않음
    "foot_margin_warn": 0.05,                 # 발 아래 여백 / 이미지 높이 < 이 값이면 주의 신호
    "distance_bins_m": [1.5, 3.0],            # 카메라~기준점 수평 거리: near < 1.5 ≤ mid < 3.0 ≤ far
    "u_bins": [1 / 3, 2 / 3],                 # 기준점(발 중앙) 투영 u / 이미지 폭: left < 1/3 ≤ center < 2/3 ≤ right
    "min_separation_m": 0.5,                  # 같은 포즈 안에서 위치 사이 최소 수평 거리
    "positions_per_pose": 3,
    "max_options": 12,
    # 비교 점수(작을수록 우선) 가중치. 부분 잘림은 탈락 사유가 아니라 점수 항목이다.
    "weights": {"crop": 1.0, "height_band": 2.0, "foot_margin": 1.0, "object_overlap": 0.5, "obstacle_gap": 0.5},
    "crop_penalty": {"guaranteed_in_frame": 0.0, "possibly_cropped": 0.5, "certainly_cropped": 1.0, "unknown": 0.5},
    "obstacle_gap_cap_m": 0.5,
}


def load_policy(path: Path | None) -> dict:
    pol = copy.deepcopy(DEFAULT_POLICY)
    if path:
        user = json.loads(Path(path).read_text(encoding="utf-8"))
        for k, v in user.items():
            if k not in pol:
                raise ValueError(f"view policy: 모르는 키 {k}")
            pol[k] = {**pol[k], **v} if isinstance(pol[k], dict) else v
    return pol


# ---------------------------------------------------------------------------------------------- 포즈별 상자
def load_bounds(path: Path | None) -> dict:
    if not path:
        return {}
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if d.get("schema") not in BOUNDS_SCHEMAS:
        raise ValueError(f"pose bounds schema {d.get('schema')!r} not in {BOUNDS_SCHEMAS!r}")
    return d.get("entries", {})


def bounds_key(pose_source: dict) -> str | None:
    if pose_source.get("kind") == "pose_ref" and pose_source.get("source_sha256"):
        return f"pose_ref_sha256:{pose_source['source_sha256']}"
    if pose_source.get("kind") == "registered" and pose_source.get("pose_id"):
        return f"pose_id:{pose_source['pose_id']}"
    return None


def pose_model(ref: StandModel, entry: dict, pose_label: str) -> StandModel:
    lo, hi = np.asarray(entry["local_min"], float), np.asarray(entry["local_max"], float)
    # IK 매니페스트 local_frame 은 x = r=[f_z,0,-f_x](캐릭터 오른쪽)로 배치 상자와 같은 식이라 좌우 부호가 정해져 있다.
    return replace(ref, pose_id=pose_label, local_min=lo, local_max=hi, x_symmetric=True,
                   front_check="verified_against_manifest_snapshot",
                   notes=[f"pose-specific bounds from probe render ({entry.get('probe', {}).get('note', '')})"])


# ---------------------------------------------------------------------------------------------- 화면 지표
def _bin(x, edges, names):
    for e, n in zip(edges, names):
        if x < e:
            return n
    return names[-1]


def view_metrics(scene, ctx, sp: dict, model: StandModel | None, policy: dict, ref_framing: dict | None) -> dict:
    """한 (포즈, 위치)의 렌더 전 화면 지표. model=None 이면 포즈별 판정은 unknown."""
    w, h = scene.size
    a, f = np.asarray(sp["anchor_world_m"], float), np.asarray(sp["facing_direction_world"], float)
    cam = np.asarray(ctx.cam_pos, float)
    dist = float(math.hypot(a[0] - cam[0], a[2] - cam[2]))
    u = float(np.atleast_2d(ctx.project(a[None]))[0][0])
    out = {"schema": SCHEMA, "camera_distance_m": round(dist, 3),
           "distance_bin": _bin(dist, policy["distance_bins_m"], ["near", "mid", "far"]),
           "anchor_u_ratio": round(u / w, 3), "u_bin": _bin(u / w, policy["u_bins"], ["left", "center", "right"]),
           "bins_method": ("distance_bin: 카메라 위치~기준점 수평 거리, distance_bins_m 경계 / u_bin: 기준점(발 중앙) "
                           "투영 u / 이미지 폭, u_bins 경계"),
           "obstacle_gap_m": sp["checks"]["observed_obstacles"].get("nearest_obstacle_gap_m"),
           "reference_framing": {"shape": "reference pose box/mesh (stand_default 등)",
                                 "status": (ref_framing or {}).get("status")},
           "part_visibility": "unknown (렌더 전: 부위별 외형 정보 없음)"}
    if model is None:
        out.update(pose_framing={"status": "unknown", "reason": "POSE_BOUNDS_MISSING"},
                   height_ratio_full=None, foot_margin_ratio=None, object_bbox_overlap=None)
        return out
    fr = box_framing(scene, model, a, f, POSE_BOX_METHOD)
    out["pose_framing"] = {k: fr.get(k) for k in ("status", "method", "overflow_px", "margins_px",
                                                   "faces_fully_outside", "corners_behind_camera") if k in fr}
    if "bbox_px" not in fr:
        out.update(height_ratio_full=None, foot_margin_ratio=None, object_bbox_overlap=None)
        return out
    (u0, v0), (u1, v1) = fr["bbox_px"]["min"], fr["bbox_px"]["max"]
    cu0, cv0, cu1, cv1 = max(u0, 0), max(v0, 0), min(u1, w), min(v1, h)
    out["full_bbox_px"] = fr["bbox_px"]
    out["clipped_bbox_px"] = {"min": [round(cu0, 2), round(cv0, 2)], "max": [round(cu1, 2), round(cv1, 2)]}
    out["height_ratio_full"] = round((v1 - v0) / h, 4)
    out["height_ratio_method"] = "full pose-box projection bbox height / image height (상자 ⊇ 메시: 실제 높이의 상한)"
    out["foot_margin_ratio"] = round((h - v1) / h, 4)
    out["head_margin_ratio"] = round(v0 / h, 4)
    lo_b, hi_b = policy["preferred_height_ratio"]
    out["in_preferred_height_band"] = lo_b <= out["height_ratio_full"] <= hi_b
    out["foot_margin_warning"] = out["foot_margin_ratio"] < policy["foot_margin_warn"]
    ov = {}
    if cu1 > cu0 and cv1 > cv0:
        region = scene.objects_mask[int(cv0):int(math.ceil(cv1)), int(cu0):int(math.ceil(cu1))]
        n = max(region.size, 1)
        ov = {scene.object_label(int(i)): round(float((region == i).sum() / n), 3)
              for i in sorted(scene.objects) if scene.objects[i]["label"] != "floor"}
    out["object_bbox_overlap"] = ov
    out["object_bbox_overlap_note"] = "자른 bbox 안 물체 마스크 비율. 실제 픽셀 가림 비율 아님"
    return out


def view_score(m: dict, policy: dict) -> dict:
    """비교 점수(작을수록 우선). 항목별 값을 같이 남긴다. 탈락 판정이 아니다."""
    wts = policy["weights"]
    st = (m.get("pose_framing") or {}).get("status", "unknown")
    terms = {"crop": policy["crop_penalty"].get(st, policy["crop_penalty"]["unknown"])}
    hr = m.get("height_ratio_full")
    lo, hi = policy["preferred_height_ratio"]
    terms["height_band"] = 0.5 if hr is None else (max(lo - hr, hr - hi, 0.0) / (hi - lo))
    terms["foot_margin"] = 0.5 if m.get("foot_margin_ratio") is None else float(m["foot_margin_warning"])
    ov = m.get("object_bbox_overlap")
    terms["object_overlap"] = 0.0 if not ov else max(ov.values())
    gap = m.get("obstacle_gap_m")
    cap = policy["obstacle_gap_cap_m"]
    terms["obstacle_gap"] = 0.0 if gap is None else -min(float(gap), cap) / cap
    total = sum(wts[k] * v for k, v in terms.items())
    return {"total": round(total, 4), "terms": {k: round(v, 4) for k, v in terms.items()}, "weights": dict(wts)}


# ---------------------------------------------------------------------------------------------- 다양화
def diversify(entries: list[dict], policy: dict) -> tuple[list[dict], list[dict]]:
    """entries: 한 포즈의 유효 위치(각각 view, score, anchor_world_m). 반환: (선택, 기록).
    1) 점수 순 2) 아직 안 쓴 (거리 구간, 좌/중/우) 칸 우선 3) 이미 고른 위치와 min_separation_m 이상."""
    order = sorted(entries, key=lambda e: (e["score"]["total"], e["id"]))
    picks, log = [], []
    used_cells = set()
    sep = policy["min_separation_m"]
    n = policy["positions_per_pose"]

    def far_enough(e):
        a = e["anchor_world_m"]
        return all(math.hypot(a[0] - p["anchor_world_m"][0], a[2] - p["anchor_world_m"][2]) >= sep for p in picks)

    while len(picks) < n:
        fresh = [e for e in order if e not in picks and far_enough(e) and e["cell"] not in used_cells]
        pool = fresh or [e for e in order if e not in picks and far_enough(e)]
        if not pool:
            break
        e = pool[0]
        picks.append(e)
        used_cells.add(e["cell"])
        log.append({"id": e["id"], "cell": list(e["cell"]), "score": e["score"]["total"],
                    "reason": "best score in a new cell" if fresh else "best score, cell already used"})
    if len(picks) < n:
        log.append({"note": f"{len(picks)} positions only: no other eligible position at >= {sep} m from picks"})
    return picks, log


def cell_counts(entries: list[dict]) -> dict:
    out = {}
    for e in entries:
        k = f"{e['cell'][0]}/{e['cell'][1]}"
        out[k] = out.get(k, 0) + 1
    return out


# ---------------------------------------------------------------------------------------------- 렌더 후 (실제)
def part_visibility_from_manifest(manifest: dict, scene) -> dict:
    """렌더 매니페스트의 몸 캡슐(실제 포즈·IK 결과) 끝점을 사진 카메라로 투영. 머리카락 제외, 사진 물체 가림 미반영."""
    seg = ((manifest.get("body_collision_proxy") or {}).get("segments") or {})
    if not seg:
        return {"status": "unknown", "reason": "manifest 에 body_collision_proxy 없음"}
    w, h = scene.size
    groups = {"head": ["head"], "torso": ["torso"], "left_hand": ["left_hand"], "right_hand": ["right_hand"],
              "left_arm": ["left_upper_arm", "left_lower_arm"], "right_arm": ["right_upper_arm", "right_lower_arm"],
              "legs_feet": ["left_upper_leg", "left_lower_leg", "left_foot", "right_upper_leg", "right_lower_leg",
                            "right_foot"]}
    out = {"method": ("render manifest body_collision_proxy capsule endpoints (a_world, b_world) projected with the "
                      "photo camera; inside = endpoint within image. hair/skirt/sleeves excluded; occlusion by photo "
                      "objects not considered")}
    for g, names in groups.items():
        pts = [p for n in names if n in seg for p in (seg[n]["a_world"], seg[n]["b_world"])]
        if not pts:
            out[g] = "unknown"
            continue
        cam = C.world_to_camera(np.asarray(pts, float), scene.R, scene.t)
        ok = cam[:, 2] > 0
        uv = C.camera_to_image(cam[ok], scene.K) if ok.any() else np.zeros((0, 2))
        inside = int(((uv[:, 0] >= 0) & (uv[:, 0] <= w) & (uv[:, 1] >= 0) & (uv[:, 1] <= h)).sum())
        out[g] = {"endpoints_inside": inside, "endpoints": len(pts),
                  "state": "inside" if inside == len(pts) else "partly_outside" if inside else "outside"}
    return out
