"""화면 잘림 판정 (상자·메시·렌더 보고서 공통 정책).

확정 기준 (2026-11-24 지시):
1. 얼굴·몸통·해당 포즈의 핵심 부위는 프레임 밖으로 잘리면 안 된다.
2. 캐릭터 전체의 95% 이상이 프레임 안에 있어야 한다. "캐릭터가 사진의 95% 를 차지" 가 아니다.
   작게 보여도 전체가 프레임 안이면 만족한다. 1 과 2 는 별도 조건이다.
3. 1·2 를 통과한 후보 사이에서 전신이 모두 프레임 안인 후보를 우선한다 (순위 기준, 필수 조건 아님).
4. 사진 물체에 의한 가림은 화면 밖 잘림과 별개로 기록한다 (이 모듈은 화면 밖 잘림만 본다).

구현 지표와 한계
- 전체 비율: 정점 수 비율 (`visible_vertex_fraction` = 프레임 안 정점 수 / 전체 정점 수). 화면 면적 비율과 다르다.
  상자 투영만 있는 렌더 전 예측에서는 상자가 프레임 안이면 1.0, 아니면 비율을 알 수 없다(unknown).
- 부위 판정 근거는 두 가지뿐이다.
  a) 전신(모든 정점 / 정점을 감싸는 상자)이 프레임 안 → 모든 부위가 프레임 안 (검증됨).
  b) 몸 캡슐의 끝점(관절 위치, 부위 메시 내부로 가정)이 프레임 밖 → 그 부위는 잘림 (검증됨).
  그 밖(캡슐 끝점이 모두 프레임 안이지만 전신은 잘림)은 unknown 이다. 캡슐 반지름은 정점 거리 85 백분위라
  부위 메시가 캡슐 밖으로 나갈 수 있어 끝점만으로 통과를 확정하지 않는다.
- 얼굴은 별도 프록시가 없어 머리 캡슐(head, 머리카락 제외)로 본다. 얼굴 ⊂ 머리.
- 핵심 부위 규칙(제안, 포즈 담당 미합의): combo 의 arms/wrists/fingers 에 지정된 쪽의 손·아래팔, coop 이 있으면
  양손. combo 가 없으면 핵심 부위를 알 수 없음(unknown).
"""
from __future__ import annotations

import numpy as np

from micut_inspect import coords as C

POLICY_VERSION = "framing_v1 (2026-11-24: face/torso/key parts not cropped + overall >= 95%, full body preferred)"
MIN_OVERALL_FRACTION = 0.95
CORE_PARTS = ("head", "torso")
FRACTION_UNIT = "vertex count fraction (in-frame vertices / all vertices); not image area"
KEY_PARTS_RULE = ("proposal: combo arms/wrists/fingers sides -> that hand + lower arm; coop -> both hands; "
                  "no combo -> unknown")
PART_SEGMENTS = {"head": ["head"], "torso": ["torso"],
                 "left_hand": ["left_hand"], "right_hand": ["right_hand"],
                 "left_lower_arm": ["left_lower_arm"], "right_lower_arm": ["right_lower_arm"]}
TIER = {"full_body": 0, "partial": 1}


def key_parts_from_combo(combo) -> list[str] | None:
    """포즈의 핵심 부위 (제안 규칙). None = 알 수 없음."""
    if not isinstance(combo, dict):
        return None
    sides = set()
    for k in ("arms", "wrists", "fingers"):
        v = combo.get(k)
        if isinstance(v, dict):
            sides |= {s for s in ("left", "right") if v.get(s)}
    if combo.get("coop"):
        sides |= {"left", "right"}
    out = []
    for s in sorted(sides):
        out += [f"{s}_hand", f"{s}_lower_arm"]
    return out


def capsule_part_states(segments: dict | None, scene, parts) -> dict:
    """몸 캡슐 끝점(world)을 사진 카메라로 투영: 끝점 하나라도 프레임 밖/카메라 뒤 → cropped, 아니면 unknown."""
    w, h = scene.size
    out = {}
    for part in parts:
        names = PART_SEGMENTS.get(part, [part])
        pts = [p for n in names if segments and n in segments for p in (segments[n]["a_world"], segments[n]["b_world"])]
        if not pts:
            out[part] = {"state": "unknown", "reason": "NO_CAPSULE"}
            continue
        cam = C.world_to_camera(np.asarray(pts, float), scene.R, scene.t)
        ok = cam[:, 2] > 0
        uv = C.camera_to_image(cam[ok], scene.K) if ok.any() else np.zeros((0, 2))
        inside = int(((uv[:, 0] >= 0) & (uv[:, 0] <= w) & (uv[:, 1] >= 0) & (uv[:, 1] <= h)).sum())
        if inside < len(pts):
            out[part] = {"state": "cropped", "endpoints_inside": inside, "endpoints": len(pts),
                         "basis": "capsule joint endpoint outside the frame"}
        else:
            out[part] = {"state": "unknown", "endpoints_inside": inside, "endpoints": len(pts),
                         "basis": "endpoints inside, but the part mesh may extend beyond the capsule"}
    return out


def verdict(stage: str, full_in_frame, overall_fraction, key_parts, part_states: dict | None = None,
            fraction_note: str | None = None) -> dict:
    """공통 판정. full_in_frame: True/False/None, overall_fraction: float|None (정점 수 비율).
    key_parts: list (빈 목록 = 핵심 부위 없음) 또는 None (알 수 없음). part_states: part -> {"state": ...}."""
    parts = list(CORE_PARTS) + [p for p in (key_parts or []) if p not in CORE_PARTS]
    out = {"policy": POLICY_VERSION, "stage": stage, "full_body_in_frame": full_in_frame,
           "key_parts_rule": KEY_PARTS_RULE, "key_parts": key_parts}
    if full_in_frame is True:
        out["overall"] = {"value": 1.0, "unit": FRACTION_UNIT, "threshold": MIN_OVERALL_FRACTION, "status": "pass"}
        out["parts"] = {p: {"state": "in_frame", "basis": "whole character in frame"} for p in parts}
        out.update(verdict="pass", tier="full_body", reasons=[])
        if key_parts is None:
            out["parts"]["key_parts"] = {"state": "in_frame", "basis": "whole character in frame (parts undefined)"}
        return out
    ov = {"value": None if overall_fraction is None else round(float(overall_fraction), 4), "unit": FRACTION_UNIT,
          "threshold": MIN_OVERALL_FRACTION}
    if fraction_note:
        ov["note"] = fraction_note
    ov["status"] = ("unknown" if overall_fraction is None
                    else "pass" if overall_fraction >= MIN_OVERALL_FRACTION else "fail")
    out["overall"] = ov
    ps = {p: dict((part_states or {}).get(p) or {"state": "unknown", "reason": "NO_PART_DATA"}) for p in parts}
    if key_parts is None:
        ps["key_parts"] = {"state": "unknown", "reason": "KEY_PARTS_UNDEFINED"}
    out["parts"] = ps
    reasons = []
    if ov["status"] == "fail":
        reasons.append("OVERALL_IN_FRAME_BELOW_95")
    reasons += [f"PART_CROPPED:{p}" for p, s in ps.items() if s["state"] == "cropped"]
    if reasons:
        out.update(verdict="fail", tier=None, reasons=reasons)
    elif ov["status"] == "unknown" or any(s["state"] != "in_frame" for s in ps.values()):
        out.update(verdict="unknown", tier=None,
                   reasons=(["OVERALL_FRACTION_UNKNOWN"] if ov["status"] == "unknown" else [])
                   + [f"PART_UNKNOWN:{p}" for p, s in ps.items() if s["state"] != "in_frame"])
    else:
        out.update(verdict="pass", tier="partial", reasons=[])
    return out


def from_box(box: dict, key_parts, part_states=None, stage="predicted_box") -> dict:
    """상자 투영(box_framing) → 예측 판정. 상자 ⊇ 정점이므로 guaranteed_in_frame 이면 전신 프레임 안."""
    st = box.get("status")
    full = True if st == "guaranteed_in_frame" else (False if st == "certainly_cropped" else None)
    out = verdict(stage, full, None, key_parts, part_states,
                  None if full else "box projection: in-frame vertex fraction not computable before render")
    out["source_status"] = st
    return out


def from_mesh(fm: dict, key_parts, part_states=None, stage="predicted_reference_mesh") -> dict:
    """정점 투영(framing_mesh) → 판정. 기준 포즈 메시이면 선택 포즈의 판정이 아니다(stage 로 구분)."""
    full = fm.get("status") == "in_frame"
    frac = fm.get("visible_vertex_fraction")
    if fm.get("vertices_behind_camera"):
        frac = None
    out = verdict(stage, full, frac, key_parts, part_states)
    out["source_status"] = fm.get("status")
    return out


def from_render(report: dict, manifest: dict | None, scene, key_parts) -> dict:
    """렌더 보고서(placement_report.projection) + 같은 렌더의 manifest 캡슐 → 실제 판정."""
    pr = report.get("projection") or {}
    full = pr.get("fully_in_frame")
    frac = pr.get("visible_vertex_fraction")
    segs = ((manifest or {}).get("body_collision_proxy") or {}).get("segments")
    parts = list(CORE_PARTS) + list(key_parts or [])
    states = capsule_part_states(segs, scene, parts) if full is not True else None
    out = verdict("rendered", True if full is True else (False if full is False else None), frac, key_parts, states,
                  "renderer projection_report visible_vertex_fraction")
    out["source"] = {"projection": {k: pr.get(k) for k in ("fully_in_frame", "visible_vertex_fraction", "bbox_px",
                                                            "vertices_behind_camera")},
                     "capsules": "render manifest body_collision_proxy" if segs else None}
    return out


def tier_rank(v: dict | None) -> int:
    return TIER.get((v or {}).get("tier"), 9)
