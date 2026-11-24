"""렌더 후 실제 보고로 (포즈, 위치) 후보를 확인한다. 렌더·합성은 실행하지 않고 그 결과 파일만 읽는다.

입력: IK 렌더러(tools/render_vrm.mjs) 출력 폴더(model_manifest.json, placement_report.json)와, 있으면
합성(tools/finalize.py) result.json. 렌더 전 예측(pose_checks.py, framing.py 예측 단계)과 섞지 않고 따로 기록한다.

판정 항목
- framing: framing.py 공통 정책, stage=rendered. 전체 비율 = 렌더러 projection.visible_vertex_fraction (정점 수 비율).
  얼굴·몸통·핵심 부위는 전신이 프레임 안이면 검증됨, 캡슐 끝점이 프레임 밖이면 잘림, 그 밖은 unknown.
- scene_penetration: 렌더러 penetration_scene (모든 정점: 머리카락·치마 포함, 관측된 사진 표면 뒤 1 cm 이상, 지지 물체
  0.30 m·그 밖 0.06 m 두께까지, 바닥 제외). null 이면 검사 미실행(depth.npy·masks.png 없음) → unknown, 통과 아님.
- body_capsules_actual / foot_support_actual: 이 위치 렌더의 실제 캡슐·발 접촉점으로 배치 검사 다시 실행 (관측 점 기준).
- ik: 다리 도달·접지·공중 여부, 발 아래 관통(penetration_below_support).
- occlusion_by_photo_objects: 합성 result.json quality.occluded_fraction (프레임 안 캐릭터 픽셀 중 사진 깊이가 더 가까워
  가려진 비율). 화면 밖 잘림과 별개이며 탈락 사유로 쓰지 않는다(기록).
- probe_vs_actual: 탐색 렌더 값을 이 위치에 옮긴 예측과 실제 manifest 의 차이 (재사용 한계 확인용).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import framing as FR
from . import pose_checks as PC

SCHEMA = "micut.render_verification/0.1 (experiment, not agreed)"


def _load(p: Path):
    return json.loads(Path(p).read_text(encoding="utf-8-sig")) if Path(p).is_file() else None


def probe_from_manifest(man: dict, key: str = "actual") -> PC.PoseProbe:
    b = man["normalized_local_bounds_m"]
    caps = {n: {k: c[k] for k in ("a_local", "b_local", "radius_m")}
            for n, c in ((man.get("body_collision_proxy") or {}).get("segments") or {}).items()}
    feet = {s: v["local"] for s, v in ((man.get("contacts") or {}).get("feet") or {}).items()} or None
    pr = man.get("pose_report") or {}
    return PC.PoseProbe.from_entry(key, {"pose_id": man.get("pose_id"), "local_min": b["min"], "local_max": b["max"],
                                         "capsules": caps, "feet_local": feet, "legs": pr.get("legs"),
                                         "airborne": pr.get("airborne")})


def probe_vs_actual(probe: PC.PoseProbe | None, actual: PC.PoseProbe) -> dict:
    if probe is None:
        return {"status": "no_probe"}
    out = {"bounds_max_abs_diff_m": round(float(max(np.abs(probe.local_min - actual.local_min).max(),
                                                    np.abs(probe.local_max - actual.local_max).max())), 4)}
    common = sorted(set(probe.capsules) & set(actual.capsules))
    if common:
        d = {n: round(float(max(np.linalg.norm(probe.capsules[n][0] - actual.capsules[n][0]),
                                np.linalg.norm(probe.capsules[n][1] - actual.capsules[n][1]))), 4) for n in common}
        worst = max(d, key=d.get)
        out["capsule_endpoint_max_diff_m"] = {"value": d[worst], "segment": worst}
    if probe.feet_local and actual.feet_local:
        out["foot_contact_max_diff_m"] = round(float(max(np.linalg.norm(probe.feet_local[s] - actual.feet_local[s])
                                                         for s in probe.feet_local if s in actual.feet_local)), 4)
    out["note"] = "캐릭터 기준 로컬 좌표 차이. 시선 고개 돌림·머리카락 정리·다리 IK 의 위치 의존성"
    return out


def verify(render_dir: Path, scene, ctx, key_parts, probe: PC.PoseProbe | None = None,
           final_result: Path | None = None) -> dict:
    render_dir = Path(render_dir)
    rep, man = _load(render_dir / "placement_report.json"), _load(render_dir / "model_manifest.json")
    out = {"schema": SCHEMA, "render_dir": str(render_dir)}
    if not rep or rep.get("status") not in ("rendered", "rendered_with_framing_warning") or not man:
        out.update(verdict="render_failed", render_status=(rep or {}).get("status"),
                   error=(rep or {}).get("error") or (rep or {}).get("code"))
        return out
    a = np.asarray(man["anchor_position"], float)
    f = np.asarray(man["facing_direction_geometry"], float)
    out["render_status"] = rep["status"]
    out["pose_id"] = man.get("pose_id")
    out["pose_source"] = man.get("pose_source")
    out["anchor_position"] = man["anchor_position"]
    # 화면 (실제)
    out["framing"] = FR.from_render(rep, man, scene, key_parts)
    # 사진 물체 관통 (렌더러, 모든 정점)
    ps = man.get("penetration_scene")
    if ps is None:
        out["scene_penetration"] = {"status": "not_run",
                                    "note": "렌더러가 depth.npy·masks.png 를 받지 못해 계산하지 않음. 통과 아님"}
    else:
        n = int(sum((ps.get("vertices") or {}).values()))
        out["scene_penetration"] = {
            "status": "fail" if n else "pass_observed_surfaces", "vertices": ps.get("vertices"),
            "by_object": {scene.object_label(int(k)): v for k, v in (ps.get("by_object_id") or {}).items()},
            "deepest_m": ps.get("deepest_m"),
            "note": ("모든 정점(머리카락·치마 포함) vs 관측된 사진 표면 뒤 1 cm~두께. 관측되지 않은 물체 뒷면·하부는 "
                     "검사하지 않음 (unobserved)")}
    out["hair_scene_clear"] = (man.get("pose_report") or {}).get("hair_scene_clear")
    actual = probe_from_manifest(man)
    out["body_capsules_actual"] = PC.body_capsule_obstacles(ctx, actual, a, f)
    out["appearance_box_actual"] = {k: v for k, v in ctx._obstacles(
        a, f, actual.local_min, actual.local_max, envelope="actual appearance box footprint (this render)").items()
        if k in ("status", "points_in_envelope", "labels_in_envelope", "nearest_obstacle_gap_m")}
    out["foot_support_actual"] = PC.foot_support(ctx, actual, a, f)
    pr = man.get("pose_report") or {}
    pen = man.get("penetration_below_support") or {}
    out["ik"] = {"legs": pr.get("legs"), "airborne": pr.get("airborne"),
                 "sole_height_above_floor_m": pr.get("sole_height_above_floor_m"),
                 "penetration_below_support": {"vertices": pen.get("vertices"), "deepest_m": pen.get("deepest_m")},
                 "notices": pr.get("notices"), "look_at": pr.get("look_at")}
    out["probe_vs_actual"] = probe_vs_actual(probe, actual)
    res = _load(final_result) if final_result else None
    if res:
        q = res.get("quality") or {}
        out["occlusion_by_photo_objects"] = {
            "occluded_fraction": q.get("occluded_fraction"),
            "unit": "occluded character pixels / character pixels inside the frame (finalize.py depth test)",
            "note": "사진 물체에 의한 가림. 화면 밖 잘림과 별개 (잘림은 framing). 탈락 사유 아님",
            "final_image": str(Path(final_result).with_name("final.jpg"))}
    else:
        out["occlusion_by_photo_objects"] = {"status": "not_run", "note": "합성(finalize.py) 결과 없음"}
    out["preserve_ik_applied"] = "unknown (IK 보고 필드 없음)"
    # 종합: 실제 렌더 기준 필수 조건
    fails, unknown = [], []
    if out["framing"]["verdict"] == "fail":
        fails.append("FRAMING_FAIL")
    elif out["framing"]["verdict"] == "unknown":
        unknown.append("FRAMING_UNKNOWN")
    sp = out["scene_penetration"]["status"]
    fails += ["SCENE_PENETRATION"] if sp == "fail" else []
    unknown += ["SCENE_PENETRATION_NOT_RUN"] if sp == "not_run" else []
    if out["body_capsules_actual"]["status"] == "fail":
        fails.append("BODY_CAPSULE_COLLISION")
    fs = out["foot_support_actual"]["status"]
    fails += ["FOOT_SUPPORT"] if fs == "fail" else []
    unknown += ["FOOT_SUPPORT_UNKNOWN"] if fs == "unknown" else []
    legs = pr.get("legs") or {}
    if pr.get("airborne") or any(not (v.get("reached", True) and v.get("feet_on_floor", True)) for v in legs.values()):
        fails.append("IK_FEET_NOT_ON_FLOOR")
    if sum((pen.get("vertices") or {}).values()):
        fails.append("PENETRATION_BELOW_SUPPORT")
    out["fails"], out["unknown"] = fails, unknown
    out["verdict"] = "fail" if fails else ("unknown" if unknown else "pass_checked")
    out["verdict_note"] = ("pass_checked = 관측된 사진 표면·관측 바닥 기준 검사와 화면 판정 통과. 미관측 공간 충돌·"
                           "자연스러움은 확인하지 않음 (사람 검토)")
    return out
