"""포즈별 지지·장애물·화면 검사 (실험, 정책 미확정).

데이터: 탐색 렌더(tools/probe_pose_bounds.py → IK 렌더러 tools/render_vrm.mjs 를 그대로 호출)의 model_manifest.json.
- normalized_local_bounds_m: 포즈·IK·머리카락 정리 후 모든 정점(머리카락·의상·손 포함)을 감싸는 캐릭터 기준 상자
- body_collision_proxy.segments: 몸 캡슐 14개 (머리카락·치마·소매·장식 제외, 반지름 = 부위 정점 거리 85 백분위)
- contacts.feet.{left,right}.local: IK 후 발 접촉점 (발바닥 근처 정점 가중 범위의 중점)
- pose_report.legs / airborne: IK 다리 도달·접지 보고

검사가 보는 것 (서로 다르다):
- body_capsules (필수): 관측된 높은 점(바닥 위 비바닥 점) vs 포즈 몸 캡슐 + 여유(서기 정책 obstacle_clearance_m).
  몸통·팔다리 관통 근사. 머리카락·치마는 보지 않는다. 캡슐 밖으로 나간 정점(약 15%)도 보지 않는다.
- appearance_box (경고): 같은 점 vs 포즈별 외형 상자 바닥 투영 + 여유. 모든 높이에 최대 폭을 적용하므로 낮은 물체를
  실제보다 크게 잡는다. 걸리면 APPEARANCE_BOX_CONTACT 경고 → 렌더 보고서 penetration_scene(모든 정점)으로 확인.
- foot_support (필수): IK 발 접촉점을 중심으로 가정 발바닥(서기 정책 0.24×0.09 m) 표본이 관측 허용 바닥 위 +
  발 영역 10 cm 안에 바닥 높이 의심 점(받침·미분류) 없음. 발 접촉점이 없으면 unknown.
- framing_policy (필수): 포즈별 상자 투영 + 캡슐 끝점 → framing.py 공통 판정 (렌더 전 예측).
- 어떤 검사도 전체 메시와 사진 물체의 충돌을 보장하지 않는다. 관측면 뒤·미관측 공간은 검사하지 않는다(통과 아님).

재사용 한계: 탐색 렌더 한 위치의 결과를 다른 위치에 옮겨 쓴다. 시선 고개 돌림(카메라 방향), 머리카락 정리(사진 물체),
다리 IK(바닥 높이)가 위치마다 달라질 수 있어 근사다. 위치별 실제 렌더 manifest 로 확인한다 (render_verify.py).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

import numpy as np

from . import framing as FR
from .manifest import horizontal_frame
from .stand import box_framing

SCHEMA = "micut.pose_checks/0.1 (experiment, not agreed)"
# 위치(기준점)만으로 정해지는 사유: 포즈와 무관하므로 기준 포즈 결과를 그대로 쓴다.
ANCHOR_REASONS = {"OUTSIDE_IMAGE", "INVALID_DEPTH_PIXEL", "OUTSIDE_CANDIDATE", "UNSUPPORTED_OBJECT", "EXCLUDED_ZONE",
                  "GROUND_HEIGHT_MISMATCH", "FACING_UNDEFINED"}
REUSE_LIMITATION = ("probe render at one position reused here: head turn toward the camera, hair clean-up against "
                    "photo objects and leg IK can differ per position (approximation; verify with a render at this "
                    "position)")


@dataclass
class PoseProbe:
    key: str
    pose_id: str | None
    local_min: np.ndarray
    local_max: np.ndarray
    capsules: dict = field(default_factory=dict)    # name -> (a_local, b_local, radius)
    feet_local: dict | None = None                  # side -> [x, y, z] local
    legs: dict | None = None
    airborne: bool | None = None
    probe: dict = field(default_factory=dict)

    @classmethod
    def from_entry(cls, key: str, e: dict) -> "PoseProbe":
        caps = {n: (np.asarray(c["a_local"], float), np.asarray(c["b_local"], float), float(c["radius_m"]))
                for n, c in (e.get("capsules") or {}).items()}
        feet = e.get("feet_local")
        return cls(key, e.get("pose_id"), np.asarray(e["local_min"], float), np.asarray(e["local_max"], float), caps,
                   {s: np.asarray(v, float) for s, v in feet.items()} if feet else None, e.get("legs"),
                   e.get("airborne"), e.get("probe") or {})

    def data_available(self) -> dict:
        return {"appearance_bounds": True, "body_capsules": len(self.capsules), "foot_contacts": bool(self.feet_local),
                "ik_legs_report": self.legs is not None}


def to_world(local, a, f) -> np.ndarray:
    fwd, r = horizontal_frame(f)
    local = np.asarray(local, float)
    return np.asarray(a, float) + local[..., :1] * r + local[..., 1:2] * np.array([0.0, 1.0, 0.0]) + local[..., 2:3] * fwd


def capsules_world(probe: PoseProbe, a, f) -> dict:
    return {n: {"a_world": to_world(pa, a, f).tolist(), "b_world": to_world(pb, a, f).tolist(), "radius_m": rad}
            for n, (pa, pb, rad) in probe.capsules.items()}


def _seg_dist(pts, A, B):
    ab = B - A
    t = np.clip(((pts - A) @ ab) / max(float(ab @ ab), 1e-12), 0, 1)
    return np.linalg.norm(pts - (A + t[:, None] * ab), axis=1)


def body_capsule_obstacles(ctx, probe: PoseProbe, a, f) -> dict:
    """관측된 높은 점 vs 몸 캡슐 + 서기 정책 여유. 캡슐 없으면 unknown."""
    clearance = ctx.policy.obstacle_clearance_m
    if not probe.capsules:
        return {"status": "unknown", "reason": "CAPSULES_MISSING"}
    pts, labs = ctx.obstacle_pts, ctx.obstacle_labels
    reach = float(max(np.abs(probe.local_min).max(), np.abs(probe.local_max).max())) + 0.5
    near = np.hypot(pts[:, 0] - a[0], pts[:, 2] - a[2]) <= reach
    P, L = pts[near], labs[near]
    gap = np.full(len(P), np.inf)
    seg_hits = {}
    for name, (pa, pb, rad) in probe.capsules.items():
        d = _seg_dist(P, to_world(pa, a, f), to_world(pb, a, f)) - rad
        h = d <= clearance
        if h.any():
            seg_hits[name] = int(h.sum())
        gap = np.minimum(gap, d)
    hit = gap <= clearance
    nearest = float(gap.min()) if len(gap) else float("inf")
    out = {"status": "fail" if hit.any() else "pass_observed_points", "points_in_envelope": int(hit.sum()),
           "segments_hit": seg_hits,
           "labels_in_envelope": {ctx.scene.object_label(int(i)): int((L[hit] == i).sum()) for i in np.unique(L[hit])},
           "nearest_obstacle_gap_m": round(nearest, 3) if np.isfinite(nearest) else round(reach, 3),
           "nearest_gap_is_lower_bound": not np.isfinite(nearest), "clearance_m": clearance,
           "envelope": f"pose body capsules x{len(probe.capsules)} (hair/skirt/sleeves excluded) + clearance",
           "note": ("관측된 앞면 점만 검사. 캡슐 반지름은 정점 거리 85 백분위라 전체 몸 메시를 감싸지 않음. 머리카락·치마는 "
                    "appearance_box 경고와 렌더 penetration_scene 으로 확인")}
    if hit.any():
        out["hit_height_range_m"] = [round(float(P[hit][:, 1].min()), 3), round(float(P[hit][:, 1].max()), 3)]
    return out


def foot_support(ctx, probe: PoseProbe, a, f) -> dict:
    if not probe.feet_local:
        return {"status": "unknown", "reason": "FOOT_CONTACTS_MISSING",
                "note": "포즈별 발 접촉점이 없어 기준 포즈 발 오프셋으로 대신하지 않음"}
    feet = [[float(v[0]), float(v[2])] for _, v in sorted(probe.feet_local.items())]
    out = ctx._support(a, f, feet_local=feet,
                       feet_from="probe render manifest contacts.feet.*.local (IK 결과, 탐색 위치)")
    legs = probe.legs or {}
    if legs and not all(v.get("reached", True) and v.get("feet_on_floor", True) for v in legs.values()):
        out = {**out, "status": "fail", "ik_legs": legs, "note": out["note"] + " / 탐색 렌더 IK: 발이 바닥에 닿지 않음"}
    if probe.airborne:
        out = {**out, "status": "fail", "airborne": True}
    return out


def evaluate(ctx, sp_ref: dict, probe: PoseProbe | None, key_parts, pose_model=None) -> dict:
    """기준 포즈 공간 후보(sp_ref) 위치에서 포즈별 검사를 한다. 반환은 공간 후보와 같은 꼴 + reference."""
    out = {k: copy.deepcopy(sp_ref.get(k)) for k in ("id", "anchor_ref", "anchor_world_m", "facing_direction_world",
                                                      "anchor_image_coord", "anchor_pixel_index")}
    out.update(schema=SCHEMA, check_mode="pose_specific_probe", reasons=[], unknown=[], warnings=[], checks={},
               reference={"status": sp_ref["status"], "reasons": sp_ref["reasons"],
                          "unknown": sp_ref.get("unknown", []), "check_mode": sp_ref.get("check_mode"),
                          "checks": sp_ref["checks"]})
    anchor_fail = sorted(set(sp_ref["reasons"]) & ANCHOR_REASONS)
    if anchor_fail or "facing_direction_world" not in sp_ref:
        out["reasons"] = anchor_fail or ["FACING_UNDEFINED"]
        out["status"] = "rejected"
        out["checks"]["position"] = {"status": "fail", "source": "reference evaluation (pose independent)"}
        return out
    out["checks"]["position"] = {"status": "pass", "source": "reference evaluation (pose independent)",
                                 "checks": ["pixel", "floor_region", "ground_height", "facing"]}
    if probe is None:
        out["unknown"].append("POSE_PROBE_MISSING")
        out["status"] = "unknown"
        return out
    a, f = np.asarray(sp_ref["anchor_world_m"], float), np.asarray(sp_ref["facing_direction_world"], float)
    ch = out["checks"]
    ch["probe"] = {"key": probe.key, "data": probe.data_available(), "probe_anchor": probe.probe.get("anchor_position"),
                   "limitation": REUSE_LIMITATION}
    out["warnings"].append("PROBE_POSITION_REUSE")
    # 발 지지
    ch["support"] = sup = foot_support(ctx, probe, a, f)
    if sup["status"] == "unknown":
        out["unknown"].append("FOOT_SUPPORT_UNKNOWN")
    elif sup["status"] == "fail":
        if sup.get("unsupported_samples"):
            out["reasons"].append("INSUFFICIENT_SUPPORT")
        if sup.get("suspicious_ground_points_near_feet"):
            out["reasons"].append("NEAR_SUSPICIOUS_GROUND")
        if sup.get("ik_legs") or sup.get("airborne"):
            out["reasons"].append("IK_FEET_NOT_ON_FLOOR")
    # 몸 캡슐 (필수) / 외형 상자 (경고)
    ch["observed_obstacles"] = body = body_capsule_obstacles(ctx, probe, a, f)
    if body["status"] == "unknown":
        out["unknown"].append("BODY_COLLISION_UNKNOWN")
    elif body["status"] == "fail":
        out["reasons"].append("BODY_CAPSULE_COLLISION")
    ch["appearance_box"] = box = ctx._obstacles(a, f, probe.local_min, probe.local_max,
                                                envelope="pose-specific appearance box footprint (probe), all heights")
    if box["status"] == "fail":
        out["warnings"].append("APPEARANCE_BOX_CONTACT")
    ch["full_mesh_collision"] = {"status": "not_checked_before_render",
                                 "note": "전체 메시(머리카락·치마 포함) vs 사진 물체는 렌더 보고서 penetration_scene 으로 확인"}
    ch["unobserved_collision"] = {"status": "unknown", "note": "물체 뒷면·하부·가려진 공간은 관측되지 않음 (통과 아님)"}
    # 화면 (예측)
    if pose_model is not None:
        ch["framing_box"] = fb = box_framing(ctx.scene, pose_model, a, f,
                                             "pose-specific appearance box projection (probe bounds)")
        parts = FR.capsule_part_states(capsules_world(probe, a, f), ctx.scene,
                                       list(FR.CORE_PARTS) + list(key_parts or []))
        ch["framing_policy"] = fp = FR.from_box(fb, key_parts, parts, stage="predicted_pose_box")
        if fp["verdict"] == "fail":
            out["reasons"].append("OUT_OF_FRAME")
        elif fp["verdict"] == "unknown":
            out["unknown"].append("FRAMING_UNKNOWN")
    else:
        ch["framing_policy"] = {"verdict": "unknown", "reasons": ["POSE_MODEL_MISSING"]}
        out["unknown"].append("FRAMING_UNKNOWN")
    out["reasons"] = sorted(set(out["reasons"]))
    out["unknown"] = sorted(set(out["unknown"]))
    out["status"] = "rejected" if out["reasons"] else ("unknown" if out["unknown"] else "eligible")
    return out


def rank_key(c: dict, image_width: int):
    """포즈별 eligible 후보 순위: 화면 단계 → 외형 상자 접촉 없음 → 몸 캡슐 여유 → 발 의심점 여유 → 화면 가로 중심 → ID."""
    ch = c["checks"]
    u = (c.get("anchor_image_coord") or [image_width / 2])[0]
    susp = ch["support"].get("nearest_suspicious_gap_m")
    return (FR.tier_rank(ch.get("framing_policy")), int("APPEARANCE_BOX_CONTACT" in c["warnings"]),
            -round(min(ch["observed_obstacles"].get("nearest_obstacle_gap_m", 0.0), 99.0), 2),
            -round(min(susp if susp is not None else 99.0, 99.0), 2), round(abs(u - image_width / 2)), c["id"])


def summary(evals: list[dict]) -> dict:
    from collections import Counter
    return {"evaluated": len(evals), "eligible": sum(e["status"] == "eligible" for e in evals),
            "unknown": sum(e["status"] == "unknown" for e in evals),
            "rejected": sum(e["status"] == "rejected" for e in evals),
            "rejection_reason_counts": dict(Counter(r for e in evals for r in e["reasons"]).most_common()),
            "unknown_reason_counts": dict(Counter(r for e in evals for r in e["unknown"]).most_common()),
            "warning_counts": dict(Counter(w for e in evals for w in e["warnings"]).most_common())}
