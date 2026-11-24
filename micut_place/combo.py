"""포즈 후보(micut.pose_candidates/0.2) × geometry.v5 → 포즈·위치 조합 선택 (배치 단계).

범위
- 포즈 후보는 만들지 않는다. 포즈 담당 출력의 후보를 읽고, 기존 서기·착석 공간 후보 생성·검사(stand.py, sit.py)를
  재사용해 각 포즈 후보의 위치·방향을 정한 뒤 조합 하나를 고른다 (규칙 또는 Jev, 실패 시 규칙 폴백).
- 출력은 제안 형식 `micut.placement_selection/0.2` (미합의). `placement` 필드 이름·의미는 micut.result/0.1 의
  placement 와 같다. 렌더 결과(status done, image, quality, timing_s)는 만들지 않는다.
- combo 는 IK 로 보내지 않는다. 렌더할 포즈 출처(pose_ref 또는 combo 해시가 같은 등록 포즈)는 pose_source.py 가
  정하고, 출처가 없는 후보는 미지원으로 기록한다.

지원 판단은 조합 ID 를 추측하지 않고 프리셋 라이브러리(--preset-library)의 base 정의로 한다.
- 서기: family=stand, support=[feet], environment=[floor] → anchor feet_center_on_ground (기존 서기 격자·검사)
- 착석: family=chair, support=[seat, feet], environment=[floor, seat], controls 에 seatHeight
        → anchor pelvis_seat_contact (기존 착석 후보·검사, 좌석 높이 범위 = 후보 requires.seat_height_m 과
          IK 범위의 교집합)
- 그 밖(한 발·쪼그리기·바닥 앉기·높은 좌석·공중·벽 기대기)은 배치 미구현 → UNSUPPORTED_* 로 제외

검사는 기준 포즈(서기 stand_default 외형 상자/메시, 착석 sit_default 메시가 있으면 그것)로 한다. 조합 포즈 자체의
외형·관절은 배치 쪽에 형상이 없어 `pose_specific_shape: not_checked` 로 남긴다.
"""
from __future__ import annotations

import copy
import hashlib
import json
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

from micut_inspect.scene import Scene

from . import jev as J
from . import sit as S
from .select import rank as stand_rank
from .stand import StandContext, StandPolicy, grid_candidates

SELECTION_SCHEMA = "micut.placement_selection/0.2 (proposal, not agreed)"
DECISION_SCHEMA = "micut.combo_decision/0.1 (proposal, not agreed)"
POSE_SCHEMA = "micut.pose_candidates/0.2"
COMBO_SCHEMA = "micut-pose-combo/0.6"
GEOMETRY_SCHEMA = "geometry.v5"
COMBO_RANK_VERSION = "combo_rank_v0.1"
QUESTION_ID = "pose_and_position"
KNOWN_REQUIRES = {"environment", "seat_height_m", "seat_ids", "wall", "surface_ids"}
EXCLUDED_SEAT_OBJECTS = ("table",)  # 테이블 상판은 좌석으로 쓰지 않음 (SEATING_PREP 제안, 포즈 쪽 seat_ids 와 같은 규칙)
REFERENCE_POSE = {"stand": "stand_default", "sit": "sit_default"}
ANCHOR = {"stand": "feet_center_on_ground", "sit": "pelvis_seat_contact"}

INSTRUCTIONS = ("Pick the option (a character pose with its best checked position) that gives the best photo: "
                "prefer the whole character visible, a readable face and front, a pose that suits the place, less "
                "covering of the main objects and comfortable margins to the image edges. Use only the information "
                "given; unknown or not checked items are unknown, not safe.")


class ComboInputError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------------------------------------- 입력
def load_json(path: Path, what: str) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ComboInputError("INVALID_INPUT", f"{what} 없음: {path}")
    except ValueError as e:
        raise ComboInputError("INVALID_INPUT", f"{what} JSON 오류: {e}")


def load_pose_candidates(path: Path) -> dict:
    d = load_json(path, "포즈 후보")
    if d.get("schema_version") != POSE_SCHEMA:
        raise ComboInputError("UNSUPPORTED_POSE_SCHEMA", f"schema_version={d.get('schema_version')!r}, 지원: {POSE_SCHEMA}")
    if not isinstance(d.get("candidates"), list):
        raise ComboInputError("INVALID_INPUT", "candidates 배열 없음")
    return d


def load_library(path: Path) -> dict:
    lib = load_json(path, "프리셋 라이브러리")
    if not isinstance(lib.get("bases"), dict):
        raise ComboInputError("INVALID_INPUT", "프리셋 라이브러리에 bases 없음")
    return lib


def geometry_summary(scene: Scene) -> dict:
    """geometry.v5 의 부가 항목을 실제 있는 것만 요약한다. v5 가 아니면 오류."""
    info, d = scene.info, scene.input_dir
    if info.get("schema_version") != GEOMETRY_SCHEMA:
        raise ComboInputError("UNSUPPORTED_GEOMETRY_SCHEMA",
                              f"schema_version={info.get('schema_version')!r}, 지원: {GEOMETRY_SCHEMA}")
    cs, se = info.get("camera_source") or {}, info.get("scale_evidence") or {}
    out = {"schema_version": GEOMETRY_SCHEMA,
           "camera": {"intrinsics": cs.get("intrinsics"), "assumed": cs.get("assumed")},
           "scale": {"calibrated": se.get("calibrated"), "reference": se.get("reference"),
                     "uncertainty_m": se.get("uncertainty_m"), "sanity": se.get("sanity")},
           "coordinate_contract": info.get("coordinate_contract"),
           "seats": [{k: s.get(k) for k in ("id", "height_m", "on_object", "object_id", "evidence")}
                     for s in (info.get("candidates") or {}).get("seats", [])],
           "seats_rejected": (info.get("candidates") or {}).get("seats_rejected"),
           "surfaces": [{k: s.get(k) for k in ("id", "kind", "object_id", "seat_id", "use", "evidence")}
                        for s in info.get("surfaces") or []],
           # 추정 면은 usable_for_contact 값과 무관하게 지지면으로 쓰지 않는다 (inference_policy 합의 전)
           "inferred_surfaces": [{"id": s.get("id"), "kind": s.get("kind"), "evidence": s.get("evidence"),
                                  "usable_for_contact": s.get("usable_for_contact"), "used_as_support": False}
                                 for s in info.get("inferred_surfaces") or []],
           "inference_policy": info.get("inference_policy")}
    ob = info.get("obstacles")
    out["obstacles"] = None if not ob else {
        "file": ob.get("file"), "exists": bool(ob.get("file")) and (d / ob["file"]).is_file(),
        "count": ob.get("count"), "used_by_checks": False,
        "note": "검사는 같은 depth.npy 에서 관측 점을 다시 계산한다 (점 없는 곳을 빈 공간으로 보지 않음)"}
    obs = info.get("observation")
    out["observation"] = None if not obs else {"grid_png": obs.get("grid_png"), "counts": obs.get("counts"),
                                               "used_by_checks": False}
    return out


def apply_depth_validity(scene: Scene) -> dict:
    """v5 depth_validity.png (경계 튐·바닥 아래 깊이 등)를 깊이 유효 마스크에 더한다. 없으면 그대로."""
    v = scene.info.get("depth_validity")
    if not v or not v.get("file"):
        return {"status": "not_provided"}
    p = scene.input_dir / v["file"]
    if not p.is_file():
        return {"status": "missing_file", "file": v["file"]}
    m = np.asarray(Image.open(p))
    if m.shape != scene.depth.shape:
        raise ComboInputError("INVALID_INPUT", f"depth_validity {m.shape} != depth {scene.depth.shape}")
    valid = m == v.get("valid_value", 255)
    before = int(scene.depth_valid.sum())
    scene.depth_valid &= valid
    return {"status": "applied", "file": v["file"], "valid_ratio": v.get("valid_ratio"),
            "pixels_removed": before - int(scene.depth_valid.sum())}


def check_pairing(pose: dict, scene: Scene, expected_job_id: str | None) -> dict:
    """같은 사진·작업인지. 두 입력이 공유하는 식별자가 없으면 'verified' 를 주지 않는다."""
    info = scene.info
    conflicts, evidence, limits = [], [], []
    src = (pose.get("scene") or {}).get("source")
    if src == "assumed_floor":
        limits.append("pose scene.source=assumed_floor: 포즈 후보가 기하 없이 만들어짐")
    elif src != info.get("schema_version"):
        conflicts.append(f"pose scene.source={src!r} != geometry schema_version={info.get('schema_version')!r}")
    else:
        evidence.append(f"scene.source == {src}")
    jid = pose.get("job_id")
    if expected_job_id is not None:
        if jid != expected_job_id:
            conflicts.append(f"pose job_id={jid!r} != 기대 job_id={expected_job_id!r}")
        else:
            evidence.append("pose job_id == 기대 job_id")
    limits.append("geometry.v5 spatial_info.json 에 job_id·사진 해시가 없어 기하와 포즈 후보를 직접 대조할 수 없음")
    seat_ids = {c.id for c in scene.candidates.values() if c.kind == "seat"}
    for c in pose.get("candidates", []):
        ref = set((c.get("requires") or {}).get("seat_ids") or [])
        if ref - seat_ids:
            conflicts.append(f"{c.get('candidate_id')}: requires.seat_ids {sorted(ref - seat_ids)} 가 기하 seats 에 없음")
        elif ref:
            evidence.append(f"{c.get('candidate_id')}: seat_ids {sorted(ref)} 가 기하 seats 에 있음")
        surf = set((c.get("requires") or {}).get("surface_ids") or [])
        known = {s.get("id") for s in info.get("surfaces") or []}
        if surf - known:
            conflicts.append(f"{c.get('candidate_id')}: requires.surface_ids {sorted(surf - known)} 가 기하 surfaces 에 없음")
    tags = set((pose.get("scene") or {}).get("tags") or [])
    usable_seats = [s for s in (info.get("candidates") or {}).get("seats", [])
                    if s.get("on_object") not in EXCLUDED_SEAT_OBJECTS]
    if src not in (None, "assumed_floor") and ("seat" in tags) != bool(usable_seats):
        conflicts.append(f"pose scene.tags seat={'seat' in tags} 와 기하 좌석(테이블 제외) {len(usable_seats)}개가 맞지 않음")
    status = "mismatch" if conflicts else "unverified"
    return {"status": status, "conflicts": conflicts, "consistent_evidence": evidence, "limitations": limits,
            "note": "unverified = 모순은 없지만 같은 사진임을 증명하는 공통 식별자가 없음"}


# ---------------------------------------------------------------------------------------------- 포즈 분류
def classify(cand: dict, lib: dict, lib_ok: bool) -> dict:
    """포즈 후보 → 배치 경로. 라이브러리 base 정의 기준이며 ID 로 의미를 추측하지 않는다."""
    cid = cand.get("candidate_id")
    out = {"candidate_id": cid, "action": None, "anchor_type": None, "reasons": [], "warnings": []}
    combo, req = cand.get("combo"), cand.get("requires")
    if not isinstance(cid, str) or not cid:
        out["reasons"].append("INVALID_CANDIDATE_ID")
    if not isinstance(combo, dict) or combo.get("schema") != COMBO_SCHEMA:
        out["reasons"].append("UNSUPPORTED_COMBO_SCHEMA")
    if not isinstance(req, dict) or not isinstance(req.get("environment"), list):
        out["reasons"].append("MISSING_REQUIRES")
    if "preserve" in cand and not isinstance(cand["preserve"], list):
        out["reasons"].append("INVALID_PRESERVE")
    # 변환기(combo-to-pose) 결과 표시 (필드 이름은 가정, 미합의). 실패·IK 미지원은 건너뛰고 이유를 남긴다.
    conv = converter_status(cand)
    if conv:
        out["converter"] = conv
        out["reasons"] += conv["reasons"]
    if not lib_ok:
        out["reasons"].append("PRESET_LIBRARY_MISMATCH")
    if out["reasons"]:
        return _cls_done(out)
    unknown = set(req) - KNOWN_REQUIRES
    if unknown:
        out["reasons"].append("UNSUPPORTED_REQUIREMENT")
        out["unknown_requires"] = sorted(unknown)
    if req.get("wall") or req.get("surface_ids"):
        out["reasons"].append("UNSUPPORTED_REQUIREMENT")
        out["unsupported"] = "벽 기대기 배치 미구현"
    bid = (combo.get("base") or {}).get("id")
    base = lib["bases"].get(bid)
    out["base"] = {"id": bid, "family": base and base.get("family"), "support": base and base.get("support"),
                   "environment": base and base.get("environment")}
    if base is None:
        out["reasons"].append("UNKNOWN_BASE")
        return _cls_done(out)
    env = sorted(req["environment"])
    if env != sorted(base.get("environment", [])):
        out["reasons"].append("REQUIRES_BASE_MISMATCH")
    controls = {c.get("key") for c in base.get("controls", [])}
    if base.get("family") == "stand" and base.get("support") == ["feet"] and env == ["floor"]:
        out["action"] = "stand"
        if combo.get("legs"):
            out["warnings"].append("CUSTOM_LEGS_FOOTPRINT_NOT_CHECKED")
    elif (base.get("family") == "chair" and sorted(base.get("support", [])) == ["feet", "seat"]
          and env == ["floor", "seat"] and "seatHeight" in controls):
        rng = req.get("seat_height_m")
        if (not isinstance(rng, list) or len(rng) != 2 or not all(isinstance(x, (int, float)) for x in rng)
                or rng[0] > rng[1]):
            out["reasons"].append("MISSING_SEAT_HEIGHT_RANGE")
        else:
            out["action"] = "sit"
            out["seat_height_m"] = [float(rng[0]), float(rng[1])]
    else:
        out["reasons"].append("UNSUPPORTED_BASE")
    if out["action"]:
        out["anchor_type"] = ANCHOR[out["action"]]
    return _cls_done(out)


CONVERTER_FIELDS = ("ik_supported", "conversion")  # 가정한 후보 필드 이름 (변환기 출력 형식 미확인)


def converter_status(cand: dict) -> dict | None:
    """후보의 변환 결과 표시를 읽는다. 표시가 없으면 None (변환 여부를 추측하지 않음)."""
    present = {k: cand[k] for k in CONVERTER_FIELDS if k in cand}
    if not present:
        return None
    reasons = []
    if present.get("ik_supported") is False:
        reasons.append("IK_UNSUPPORTED_BY_CONVERTER")
    elif "ik_supported" in present and present["ik_supported"] is not True:
        reasons.append("INVALID_IK_SUPPORTED")
    conv = present.get("conversion")
    if conv is not None:
        ok = conv.get("ok") if isinstance(conv, dict) else None
        st = conv.get("status") if isinstance(conv, dict) else None
        if ok is False or st in ("failed", "error"):
            reasons.append("CONVERSION_FAILED")
        elif not (ok is True or st in ("ok", "success", "succeeded")):
            reasons.append("CONVERSION_STATUS_UNKNOWN")
    return {"fields": copy.deepcopy(present), "reasons": reasons,
            "note": "필드 이름(ik_supported, conversion.ok/status)은 배치 쪽 가정. 변환기 출력 형식 확인 필요"}


def _cls_done(out):
    out["reasons"] = sorted(set(out["reasons"]))
    out["status"] = "supported" if not out["reasons"] else "unsupported"
    if out["reasons"]:
        out["action"] = out["anchor_type"] = None
    return out


# ---------------------------------------------------------------------------------------------- 공간 후보
def _pool_summary(cands, ranked):
    return {"generated": len(cands), "eligible": len(ranked),
            "unknown": sum(x["status"] == "unknown" for x in cands),
            "unknown_reason_counts": dict(Counter(r for x in cands for r in x.get("unknown", [])).most_common()),
            "rejection_reason_counts": dict(Counter(r for x in cands for r in x["reasons"]).most_common()),
            "rule_ranking": [x["id"] for x in ranked]}


def stand_pool(ctx: StandContext) -> dict:
    cands = grid_candidates(ctx)
    ranked = stand_rank([c for c in cands if c["status"] == "eligible"], ctx.scene.size[0])
    return {"action": "stand", "reference_pose": "stand_default", "check_mode": "mesh" if ctx.shape is not None
            else "box", "candidates": cands, "ranked": ranked, "summary": _pool_summary(cands, ranked)}


def sit_pool(ctx: StandContext, rng: tuple, pose_info=None) -> dict:
    sc = ctx.scene
    seats = {i: c for i, c in sc.candidates.items() if c.kind == "seat"}
    excluded = {i: c.on_object for i, c in seats.items() if c.on_object in EXCLUDED_SEAT_OBJECTS}
    pol = S.SitPolicy(support_height_m=tuple(rng))
    sctx = S.SitContext(ctx, pol, pose_info)
    cands, geo = S.sit_candidates(sctx, set(seats) - set(excluded))
    ranked = S.rank([c for c in cands if c["status"] == "eligible"], sc.size[0])
    in_range = [g["seat_id"] for g in geo if rng[0] <= g["height_m"] <= rng[1]]
    return {"action": "sit", "reference_pose": "sit_default", "seat_height_m": list(rng),
            "check_mode": "mesh" if ctx.shape is not None else "geometry_only",
            "observed_seats": geo, "excluded_seats": [{"seat_id": i, "on_object": o} for i, o in excluded.items()],
            "observed_seats_in_range": in_range,
            "candidates": cands, "ranked": ranked, "summary": _pool_summary(cands, ranked)}


# ---------------------------------------------------------------------------------------------- 조합·선택
def _framing_tier(sp: dict) -> int:
    from .framing import tier_rank
    from .select import framing_effective
    return tier_rank(framing_effective(sp["checks"]))


def combo_rank_key(c: dict):
    """1) 기준 포즈 화면 판정 확실성 2) 포즈 쪽 score(포즈 선호 참고값, 안전성 아님) 3) 포즈 후보 입력 순서."""
    s = c["pose"].get("score")
    s = float(s) if isinstance(s, (int, float)) and not isinstance(s, bool) else 0.0
    return (_framing_tier(c["spatial"]), -s, c["pose_index"])


def summarize(c: dict) -> str:
    """Jev 요약: 좌표·후보 ID 없음."""
    p, combo = c["pose"], c["pose"].get("combo") or {}
    name = (combo.get("meta") or {}).get("name") or "unnamed pose"
    head = f"{'standing' if c['action'] == 'stand' else 'seated'} pose '{name}'"
    if p.get("reason"):
        head += f" (pose note: {p['reason']})"
    spatial = J.summarize(c["spatial"]) if c["action"] == "stand" else S.summarize(c["spatial"])
    return f"{head}; position check with reference {REFERENCE_POSE[c['action']]} shape: {spatial}"


def scene_state(scene: Scene) -> str:
    labels = ", ".join(o["label"] for _, o in sorted(scene.objects.items()))
    w, h = scene.size
    return (f"Photo {w}x{h} px. Segmentation labels: {labels}. Camera about {float(scene.t[1]):.2f} m above the "
            "floor. Character: 1.58 m tall. Each option is one candidate pose with the best position found for it. "
            "Position checks (observed floor or seat support, observed obstacles, framing) used a reference "
            "standing or seated shape, not the exact option pose. Unknown: hidden geometry, exact pose silhouette.")


def build_combos(pose: dict, classes: list[dict], pools: dict) -> tuple[list[dict], dict]:
    combos, per_pose = [], {}
    raw = {c.get("candidate_id"): (i, c) for i, c in enumerate(pose["candidates"])}
    for cl in classes:
        cid = cl["candidate_id"]
        if cl["status"] != "supported":
            per_pose[cid] = {"status": "unsupported", "reasons": cl["reasons"]}
            continue
        key = "stand" if cl["action"] == "stand" else ("sit", tuple(cl["seat_height_m"]))
        pool = pools[key]
        if not pool["ranked"]:
            reason = ("NO_OBSERVED_SEAT_IN_RANGE" if cl["action"] == "sit" and not pool["observed_seats_in_range"]
                      else "NO_VALID_CANDIDATE")
            per_pose[cid] = {"status": "no_valid_placement", "reasons": [reason], "pool": _pool_key(key)}
            continue
        i, c = raw[cid]
        best = pool["ranked"][0]
        per_pose[cid] = {"status": "has_placement", "best_spatial_id": best["id"], "pool": _pool_key(key),
                         "alternatives": [x["id"] for x in pool["ranked"][1:4]]}
        combos.append({"id": f"{cid}|{best['id']}", "status": "eligible", "action": cl["action"],
                       "pose_index": i, "pose": c, "class": cl, "spatial": best})
    combos.sort(key=combo_rank_key)
    return combos, per_pose


def _pool_key(key):
    return "stand" if key == "stand" else f"sit[{key[1][0]:.2f},{key[1][1]:.2f}]"


# ---------------------------------------------------------------------------------------------- 포즈 × 위치 (실험)
VIEW_RANK_VERSION = "combo_view_rank_v0.1 (experiment)"
VIEW_QUESTION_ID = "pose_and_position_view"
VIEW_INSTRUCTIONS = (
    "Pick one option: a character pose together with a position in the photo. Prefer the option that would look "
    "most natural as a photo: the face, body and the pose's key gesture readable, a character size that suits the "
    "scene, comfortable space below the feet, and less covering of the main objects. Framing rule: the face, body "
    "and the pose's key gesture must not be cut by the image edge and at least 95% of the character must be inside "
    "the image; a character that is small because it is far away is fine. Prefer the whole character inside. The "
    "options are text summaries computed from geometry and box projections, not images; predicted values are "
    "approximate and unknown items are unknown.")


def build_view_combos(pose: dict, classes: list[dict], pools: dict, ctxs: dict, scene, ref_models: dict,
                      bounds: dict, policy: dict) -> tuple[list[dict], dict]:
    """포즈마다 유효 위치 전부에 포즈별 화면 지표를 매기고 서로 다른 위치를 최대 positions_per_pose 곳 고른다."""
    from . import pose_view as PV
    combos, per_pose = [], {}
    raw = {c.get("candidate_id"): (i, c) for i, c in enumerate(pose["candidates"])}
    for cl in classes:
        cid = cl["candidate_id"]
        if cl["status"] != "supported":
            per_pose[cid] = {"status": "unsupported", "reasons": cl["reasons"]}
            continue
        key = "stand" if cl["action"] == "stand" else ("sit", tuple(cl["seat_height_m"]))
        pool, ctx = pools[key], ctxs[key]
        if not pool["ranked"]:
            reason = ("NO_OBSERVED_SEAT_IN_RANGE" if cl["action"] == "sit" and not pool["observed_seats_in_range"]
                      else "NO_VALID_CANDIDATE")
            per_pose[cid] = {"status": "no_valid_placement", "reasons": [reason], "pool": _pool_key(key)}
            continue
        i, c = raw[cid]
        bkey = PV.bounds_key(cl.get("pose_source") or {})
        entry = bounds.get(bkey) if bkey else None
        model = PV.pose_model(ref_models[cl["action"]], entry, cid) if entry else None
        entries = []
        for sp in pool["ranked"]:
            ch = sp["checks"]
            ref_fr = ch.get("framing_mesh", ch.get("framing_box"))
            m = PV.view_metrics(scene, ctx, sp, model, policy, ref_fr)
            entries.append({"id": sp["id"], "sp": sp, "view": m, "score": PV.view_score(m, policy),
                            "anchor_world_m": sp["anchor_world_m"], "cell": (m["distance_bin"], m["u_bin"])})
        picks, log = PV.diversify(entries, policy)
        per_pose[cid] = {"status": "has_placement", "pool": _pool_key(key), "eligible_positions": len(entries),
                         "eligible_by_cell": PV.cell_counts(entries), "selected_positions": len(picks),
                         "bounds_key": bkey, "pose_bounds": "available" if entry else "missing",
                         "pose_bounds_probe": (entry or {}).get("probe"), "diversify_log": log}
        for e in picks:
            combos.append({"id": f"{cid}|{e['id']}", "status": "eligible", "action": cl["action"], "pose_index": i,
                           "pose": c, "class": cl, "spatial": e["sp"], "view": e["view"], "score": e["score"]})
    combos.sort(key=lambda x: (x["score"]["total"], x["pose_index"], x["id"]))
    return combos, per_pose


def build_pose_check_combos(pose: dict, classes: list[dict], pools: dict, ctx, scene, ref_model, bounds: dict,
                            policy: dict) -> tuple[list[dict], dict, dict]:
    """(실험) 포즈별 검사: 기준 포즈 공간 후보 전부(탈락 포함)를 탐색 렌더 manifest 의 그 포즈 캡슐·외형·발로 다시 검사한다.
    위치 사유(바닥 영역·높이·화면 안 픽셀)는 포즈와 무관해 기준 결과를 쓰고, 지지·장애물·화면은 포즈별로 다시 판정한다.
    포즈별 데이터가 없으면 그 포즈는 unknown 으로 두고 기준 포즈 결과로 대신하지 않는다.
    반환: (선택지, per_pose, 포즈별 평가 기록)."""
    from . import framing as FR
    from . import pose_checks as PC
    from . import pose_view as PV
    combos, per_pose, records = [], {}, {}
    raw = {c.get("candidate_id"): (i, c) for i, c in enumerate(pose["candidates"])}
    for cl in classes:
        cid = cl["candidate_id"]
        if cl["status"] != "supported":
            per_pose[cid] = {"status": "unsupported", "reasons": cl["reasons"]}
            continue
        if cl["action"] != "stand":
            per_pose[cid] = {"status": "pose_checks_unknown", "reasons": ["POSE_CHECKS_STAND_ONLY"],
                             "note": "착석 포즈별 탐색 검사 미구현. 기준 포즈 결과로 대신하지 않음"}
            continue
        i, c = raw[cid]
        bkey = PV.bounds_key(cl.get("pose_source") or {})
        entry = bounds.get(bkey) if bkey else None
        if entry is None:
            per_pose[cid] = {"status": "pose_checks_unknown", "reasons": ["POSE_PROBE_MISSING"], "bounds_key": bkey}
            continue
        probe = PC.PoseProbe.from_entry(bkey, entry)
        model = PV.pose_model(ref_model, entry, cid)
        key_parts = FR.key_parts_from_combo(c.get("combo"))
        evals = [PC.evaluate(ctx, sp, probe, key_parts, model) for sp in pools["stand"]["candidates"]]
        evaluated = [e for e in evals if e["checks"].get("position", {}).get("status") == "pass"]
        eligible = sorted([e for e in evaluated if e["status"] == "eligible"],
                          key=lambda e: PC.rank_key(e, scene.size[0]))
        records[cid] = {"bounds_key": bkey, "key_parts": key_parts, "data": probe.data_available(),
                        "probe": entry.get("probe"), "summary": PC.summary(evaluated),
                        "anchor_rejected": len(evals) - len(evaluated), "evaluations": [_compact(e) for e in evaluated]}
        if not eligible:
            per_pose[cid] = {"status": "no_valid_placement", "reasons": ["NO_VALID_CANDIDATE"], "pool": "stand",
                             "pose_checks": records[cid]["summary"],
                             "unknown_positions": [e["id"] for e in evaluated if e["status"] == "unknown"]}
            continue
        entries = []
        for sp in eligible:
            m = PV.view_metrics(scene, ctx, sp, model, policy, sp["reference"]["checks"].get(
                "framing_mesh", sp["reference"]["checks"].get("framing_box")))
            m["framing_policy"] = sp["checks"]["framing_policy"]
            m["check_basis"] = "pose_specific_probe"
            m["appearance_box_contact"] = "APPEARANCE_BOX_CONTACT" in sp["warnings"]
            entries.append({"id": sp["id"], "sp": sp, "view": m, "score": PV.view_score(m, policy),
                            "anchor_world_m": sp["anchor_world_m"], "cell": (m["distance_bin"], m["u_bin"])})
        # 필수 조건 통과 후보 사이: 화면 단계(전신 우선)가 먼저, 그다음 실험 점수
        entries.sort(key=lambda e: (FR.tier_rank(e["view"]["framing_policy"]), e["score"]["total"], e["id"]))
        picks, log = PV.diversify(entries, policy)
        per_pose[cid] = {"status": "has_placement", "pool": "stand", "check_basis": "pose_specific_probe",
                         "eligible_positions": len(entries), "eligible_by_cell": PV.cell_counts(entries),
                         "selected_positions": len(picks), "bounds_key": bkey, "pose_checks": records[cid]["summary"],
                         "unknown_positions": [e["id"] for e in evaluated if e["status"] == "unknown"],
                         "diversify_log": log}
        for e in picks:
            combos.append({"id": f"{cid}|{e['id']}", "status": "eligible", "action": "stand", "pose_index": i,
                           "pose": c, "class": cl, "spatial": e["sp"], "view": e["view"], "score": e["score"]})
    combos.sort(key=lambda x: (FR.tier_rank(x["view"]["framing_policy"]), x["score"]["total"], x["pose_index"], x["id"]))
    return combos, per_pose, records


def _compact(e: dict) -> dict:
    ch, ref = e["checks"], e["reference"]
    st = lambda d: (d or {}).get("status")  # noqa: E731
    return {"id": e["id"], "anchor_world_m": e["anchor_world_m"], "status": e["status"], "reasons": e["reasons"],
            "unknown": e["unknown"], "warnings": e["warnings"],
            "pose": {"support": st(ch.get("support")), "body_capsules": st(ch.get("observed_obstacles")),
                     "body_capsule_labels": (ch.get("observed_obstacles") or {}).get("labels_in_envelope"),
                     "appearance_box": st(ch.get("appearance_box")),
                     "appearance_box_labels": (ch.get("appearance_box") or {}).get("labels_in_envelope"),
                     "framing_box": st(ch.get("framing_box")),
                     "framing_verdict": (ch.get("framing_policy") or {}).get("verdict"),
                     "framing_reasons": (ch.get("framing_policy") or {}).get("reasons")},
            "reference": {"status": ref["status"], "reasons": ref["reasons"], "unknown": ref["unknown"],
                          "check_mode": ref["check_mode"],
                          "framing_verdict": (ref["checks"].get("framing_policy") or {}).get("verdict")}}


def summarize_view(c: dict) -> str:
    """Jev 요약(포즈 × 위치): 좌표·후보 ID 없음. 이미지가 아니라 기하·상자 투영 계산값임을 밝힌다."""
    p, combo, v = c["pose"], c["pose"].get("combo") or {}, c["view"]
    name = (combo.get("meta") or {}).get("name") or "unnamed pose"
    parts = [f"{'standing' if c['action'] == 'stand' else 'seated'} pose '{name}'"]
    if p.get("reason"):
        parts.append(f"pose note: {p['reason']}")
    parts.append(f"position: {v['distance_bin']} (about {v['camera_distance_m']:.1f} m from the camera), "
                 f"{v['u_bin']} part of the image")
    st = (v.get("pose_framing") or {}).get("status", "unknown")
    fp = v.get("framing_policy")
    if fp is not None:
        parts.append("predicted framing for this pose (box projection, before render): "
                     + ("whole character inside the image" if fp.get("tier") == "full_body"
                        else "face, body and key parts inside, at least 95% of the character inside"))
    elif st == "unknown":
        parts.append("framing for this exact pose: unknown")
    else:
        parts.append(f"predicted framing for this pose (box projection): {st.replace('_', ' ')}")
    if v.get("height_ratio_full") is not None:
        parts.append(f"predicted character height about {v['height_ratio_full'] * 100:.0f}% of image height "
                     f"(upper bound), space below feet {v['foot_margin_ratio'] * 100:.0f}% of image height")
    if v.get("object_bbox_overlap"):
        ov = ", ".join(f"{k} {x * 100:.0f}%" for k, x in v["object_bbox_overlap"].items() if x >= 0.01)
        if ov:
            parts.append(f"character box area shared with objects (box overlap, not pixel occlusion): {ov}")
    if v.get("obstacle_gap_m") is not None:
        basis = " (body of this pose, hair and skirt not included)" if v.get("check_basis") == "pose_specific_probe" else ""
        parts.append(f"clearance to nearest observed tall obstacle{basis} {v['obstacle_gap_m']:.2f} m")
    if v.get("appearance_box_contact"):
        parts.append("hair or skirt may touch a nearby object (box estimate, to be checked in the render)")
    return "; ".join(parts)


def scene_state_view(scene: Scene, pose_checks: bool = False) -> str:
    labels = ", ".join(o["label"] for _, o in sorted(scene.objects.items()))
    w, h = scene.size
    basis = ("Support, obstacle and framing checks used the exact pose (body capsules, foot contacts and a box "
             "around the pose from one probe render; approximate at other positions)."
             if pose_checks else
             "Support and obstacle checks used a reference shape; framing values use a box around the exact pose "
             "when available.")
    return (f"Photo {w}x{h} px (not shown; text only). Segmentation labels: {labels}. Camera about "
            f"{float(scene.t[1]):.2f} m above the floor. Character: 1.58 m tall. Each option is one pose at one "
            f"checked position; a pose can appear at up to three different positions. {basis}")


def select(combos, scene, selector, cfg, transport, kind, view: bool = False, pose_checks: bool = False) -> dict:
    if selector == "rule" or not combos:
        if not combos:
            return {"status": "no_valid_candidate", "source": None, "candidate": None,
                    "reason_codes": ["NO_VALID_CANDIDATE"]}
        return {"status": "selected", "source": "rule", "candidate": combos[0], "reason_codes": [],
                "jev": {"called": False, "skip_reason": "SELECTOR_RULE"}}
    if view:
        return J.choose(combos, scene_state_view(scene, pose_checks), cfg, transport, kind, summarize_view, VIEW_INSTRUCTIONS,
                        VIEW_QUESTION_ID, VIEW_RANK_VERSION)
    return J.choose(combos, scene_state(scene), cfg, transport, kind, summarize, INSTRUCTIONS, QUESTION_ID,
                    COMBO_RANK_VERSION)


# ---------------------------------------------------------------------------------------------- 출력
PRESERVE_IK_STATUS = ("unknown: 현재 IK 코드(web/·tools/·micut_ik/)에 preserve 를 읽는 부분이 없고 "
                      "적용·유지 여부를 보고하는 필드도 없음")
OPEN_QUESTIONS = [
    "포즈 후보 안의 pose_ref·pose_id 필드 이름과 위치 (people.json 의 pose_ref 는 인물 관측 파일이라 의미가 다름)",
    "후보 pose_ref 의 기준 폴더 (지금은 pose_candidates.json 폴더로 가정)",
    "등록 파일의 combo 해시 필드 이름·정규화 규칙 (지금은 source.combo_sha256 + combo_hash_rule 로 가정)",
    "IK 가 preserve 를 적용하고 유지 여부를 보고할지, 보고 필드 이름",
    "변환기 결과 표시 필드: ik_supported, conversion.ok/status (배치 쪽 가정)",
    "pose_id 생성 책임 (포즈 단계 / 변환기 / 배치). 지금 실험 입력은 임시 ID",
    "포즈의 핵심 부위 정의 (지금은 combo arms/wrists/fingers/coop 에서 손·아래팔로 추정하는 제안 규칙)",
    "착석 좌판 범위: 포즈 후보 requires.seat_height_m(라이브러리 seatHeight)과 IK 범위 중 어느 쪽이 기준인지",
]


def preserve_block(pose_cand: dict, request: dict | None) -> dict:
    present = "preserve" in pose_cand
    return {"present_in_candidate": present,
            "value": copy.deepcopy(pose_cand.get("preserve")) if present else None,
            "passed_to_placement_json": bool(request is not None and present and "preserve" in request
                                             and request["preserve"] == pose_cand["preserve"]),
            "ik_applied": PRESERVE_IK_STATUS, "ik_report": None}


def selection_output(sel: dict, scene: Scene, floor_cand_id, pose: dict, pose_meta: dict) -> dict:
    """render_request 는 닫힌 상태로 만든다. render_input 을 쓰고 IK 입력 검사를 통과한 뒤에만 __main__ 이 연다."""
    c = sel["candidate"]
    sp, action, src = c["spatial"], c["action"], c["class"]["pose_source"]
    if action == "stand":
        support_id, facing_rule, support_type = int(floor_cand_id), "look_at_camera", "floor"
    else:
        support_id, facing_rule, support_type = int(sp["anchor_ref"]["seat_id"]), "world_direction", "seat"
    surf = next((s["id"] for s in scene.info.get("surfaces") or []
                 if support_type == "seat" and s.get("kind") == "seat" and s.get("seat_id") == support_id), None)
    placement = {"action": action, "pose_id": None, "anchor_type": ANCHOR[action],
                 "anchor_position": [float(x) + 0.0 for x in sp["anchor_world_m"]],  # -0.0 → 0.0
                 "facing_direction": [float(x) + 0.0 for x in sp["facing_direction_world"]],
                 "support_candidate_id": support_id, "selection": sel["source"]}
    pose_mode = sp.get("check_mode") == "pose_specific_probe"
    checks = sp["reference"]["checks"] if pose_mode else sp["checks"]
    return {
        "schema": SELECTION_SCHEMA, "status": "selected", "job_id": pose.get("job_id"),
        "render_request": {"allowed": False, "reason_code": "RENDER_INPUT_NOT_WRITTEN", "render_input": None},
        "placement": placement,
        "placement_frame": {
            "coordinate_frame": "geometry_world", "unit": "m", "facing_rule": facing_rule,
            "facing_note": ("look_at_camera: facing_direction 는 IK 와 같은 식(기준점→카메라 수평 방향)으로 계산한 값"
                            if facing_rule == "look_at_camera" else "좌석 앞 방향 (좌판 짧은 축)"),
            "axis_conversion": "없음. geometry_world(좌수계) 그대로이며 렌더 좌표 변환은 IK·렌더 쪽에서 1회",
            "support_type": support_type, "support_surface_id": surf,
            "spatial_candidate_id": sp["id"]},
        "pose_source": copy.deepcopy(src),
        "preserve": preserve_block(c["pose"], None),
        "pose_candidate": copy.deepcopy(c["pose"]),
        "pose_candidates_file": pose_meta,
        "checks": {"reference_shape_checks": {k: v["status"] for k, v in checks.items()
                                              if isinstance(v, dict) and "status" in v},
                   "reference_pose": REFERENCE_POSE[action],
                   "reference_shape_note": (f"지지·장애물·화면 검사는 기준 포즈 {REFERENCE_POSE[action]} 외형으로 했다. "
                                            "이 판정을 선택 포즈의 화면 판정으로 읽지 않는다"),
                   "pose_specific_framing": ((c.get("view") or {}).get("pose_framing")
                                             or {"status": "unknown", "reason": "POSE_BOUNDS_NOT_USED"}),
                   "pose_view": c.get("view"),
                   "view_score": c.get("score"),
                   "pose_specific_collision": (
                       {k: (sp["checks"].get(k) or {}).get("status") for k in ("observed_obstacles", "appearance_box",
                                                                             "support", "full_mesh_collision")}
                       if pose_mode else "not_checked (기준 포즈 외형으로만 검사)"),
                   "pose_specific_checks": ({"basis": "pose_specific_probe (micut_place/pose_checks.py)",
                                             "status": sp["status"], "reasons": sp["reasons"],
                                             "unknown": sp["unknown"], "framing_policy": sp["checks"]["framing_policy"],
                                             "body_capsules": sp["checks"]["observed_obstacles"],
                                             "appearance_box": sp["checks"]["appearance_box"],
                                             "foot_support": sp["checks"]["support"],
                                             "probe": sp["checks"].get("probe"),
                                             "reference_status": {k: sp["reference"][k] for k in
                                                                  ("status", "reasons", "unknown", "check_mode")}}
                                            if pose_mode else None),
                   "framing_policy_reference": checks.get("framing_policy"),
                   "verification": ("predicted before render: framing/collision/support verified only by a render "
                                    "report at this position (render_verify.py)"),
                   "warnings": sp.get("warnings", []) + c["class"].get("warnings", [])},
        "ik_handoff": {"combo": "not_sent (합의: IK 는 combo 를 받지 않음. 배치도 combo 를 변환하지 않음)",
                       "open_questions": OPEN_QUESTIONS},
        "not_render_result": "렌더·합성 전 배치 결과. image·quality·timing_s 는 렌더 쪽이 만든다",
        "error": None}


def open_render_request(doc: dict, request: dict, check: dict) -> None:
    """render_input 검사 결과를 결과 문서에 반영한다. 통과했을 때만 pose_id 를 채우고 렌더 요청을 연다."""
    ok = check["status"] == "pass"
    doc["render_request"] = {"allowed": ok, "reason_code": None if ok else "RENDER_INPUT_CHECK_FAILED",
                             "render_input": "render_input/placement.json" if ok else None,
                             "check": check}
    doc["placement"]["pose_id"] = request["pose_id"] if ok else None
    doc["preserve"] = preserve_block(doc["pose_candidate"], request if ok else None)
    if ok and "pose_ref" in request:
        doc["pose_source"]["render_input_pose_ref"] = request["pose_ref"]


def failure_output(code: str, kind: str, message: str, detail, pose: dict | None) -> dict:
    be = {"FLOOR_NOT_FOUND": "FLOOR_NOT_FOUND", "INPUT_MISMATCH": "INTERNAL_ERROR"}.get(code, "NO_VALID_PLACEMENT")
    return {"schema": SELECTION_SCHEMA, "status": "failed", "job_id": (pose or {}).get("job_id"),
            "render_request": {"allowed": False, "reason_code": code, "render_input": None},
            "placement": None, "pose_candidate": None,
            "error": {"code": code, "kind": kind, "stage": "placement", "message": message, "detail": detail,
                      "be_error_code_proposal": be,
                      "kinds": "insufficient_info = 판단할 정보 없음 / unsupported = 배치 미구현 포즈 또는 검증된 포즈 출처 없음 / "
                               "requirement_unmet = 요구 지지면이 관측되지 않음 / check_failed = 공간 검사 또는 렌더 입력 검사 실패 / "
                               "input_mismatch = 입력 세트 불일치"}}


def failure_kind(per_pose: dict, classes: list[dict]) -> tuple[str, str]:
    if not any(c["status"] == "supported" for c in classes):
        if any(c.get("pose_source") for c in classes):
            return "NO_VERIFIED_POSE_SOURCE", "unsupported"
        return "NO_SUPPORTED_POSE", "unsupported"
    statuses = {v["status"] for v in per_pose.values()} - {"unsupported"}
    if statuses == {"pose_checks_unknown"}:  # 포즈별 데이터가 없어 판정 불가 (기준 포즈 결과로 대신하지 않음)
        return "POSE_CHECKS_UNKNOWN", "insufficient_info"
    reasons = {r for v in per_pose.values() if v["status"] == "no_valid_placement" for r in v["reasons"]}
    if reasons == {"NO_OBSERVED_SEAT_IN_RANGE"}:
        return "NO_VALID_PLACEMENT", "requirement_unmet"
    return "NO_VALID_PLACEMENT", "check_failed"


def render_guard_violations(doc: dict, out_dir: Path) -> list[str]:
    """쓰기 직전 확인: 렌더 요청은 검증된 포즈 출처 + 검사 통과한 render_input 이 있을 때만 (빈 목록 = 정상)."""
    bad = []
    rr = doc.get("render_request") or {}
    p, src = doc.get("placement"), doc.get("pose_source") or {}
    ri = Path(out_dir) / "render_input" / "placement.json"
    if rr.get("allowed") is True:
        if p is None or not p.get("pose_id") or p.get("pose_id") != src.get("pose_id"):
            bad.append("placement.pose_id 가 검증된 포즈 출처와 다름")
        if src.get("status") != "ready" or src.get("kind") not in ("pose_ref", "registered"):
            bad.append("포즈 출처가 ready 가 아님")
        if src.get("kind") == "registered" and (not src.get("registry_combo_sha256")
                                                or src.get("registry_combo_sha256") != src.get("candidate_combo_sha256")):
            bad.append("등록 포즈 combo 해시가 일치하지 않음")
        if (rr.get("check") or {}).get("status") != "pass":
            bad.append("render_input 검사 통과 기록 없음")
        if not ri.exists():
            bad.append("render_input/placement.json 없음")
        else:
            req = json.loads(ri.read_text(encoding="utf-8"))
            if req.get("pose_id") != (p or {}).get("pose_id"):
                bad.append("render_input pose_id 가 결과와 다름")
            if "preserve" in (doc.get("pose_candidate") or {}) and req.get("preserve") != doc["pose_candidate"]["preserve"]:
                bad.append("preserve 가 원본 후보와 다름")
    else:
        if p is not None and p.get("pose_id") is not None:
            bad.append("렌더 요청이 닫혀 있는데 placement.pose_id 가 채워짐")
        if ri.exists():
            bad.append("렌더 요청이 닫혀 있는데 render_input/placement.json 이 있음")
    return bad
