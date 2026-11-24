"""포즈별 지지·장애물 검사, 공통 화면 잘림 판정, 렌더 후 검증, 변환기 표시 처리.

실제 입력: data/chair2_v5 기하 (box 모드 StandContext), data/chair2_v5_pose 포즈 후보.
탐색 렌더 값(캡슐·외형 상자·발 접촉점), 렌더 보고서·manifest·합성 결과는 이 파일 안에서 만든 합성값이다.
렌더는 실행하지 않는다.
"""
import copy
import json
from pathlib import Path

import numpy as np
import pytest

from micut_inspect.scene import load_scene
from micut_place import combo as CB
from micut_place import framing as FR
from micut_place import pose_checks as PC
from micut_place import render_verify as RV
from micut_place.manifest import load_stand_model
from micut_place.select import rank_key
from micut_place.stand import StandContext, StandPolicy, box_framing
from test_combo import GEO, MANIFEST, POSE, load, run, with_pose_ref, workshop_entry  # noqa: F401

pytestmark = pytest.mark.skipif(not GEO.is_dir(), reason="chair2 v5 입력 없음")
A = np.array([0.0, 0.0, 1.6])      # chair2 진단 위치 A (벤치 바로 앞). 테스트 재현용 좌표
NEAR = np.array([0.1, 0.0, 1.3])
FAR = np.array([-1.0, 0.0, 3.4])


def slim_probe(extra_caps=None, feet=True, bounds=((-0.34, 0.0, -0.26), (0.34, 1.58, 0.16))) -> dict:
    """합성 탐색 결과: 마른 서기 몸 캡슐 14개, 발 접촉점, 외형 상자(머리카락 폭 포함)."""
    caps = {"torso": ([0, 0.84, 0], [0, 1.29, -0.03], 0.09), "head": ([0, 1.33, -0.04], [0, 1.44, -0.07], 0.11)}
    for s, x in (("left", -1), ("right", 1)):
        caps.update({f"{s}_upper_arm": ([0.11 * x, 1.25, -0.03], [0.17 * x, 1.02, -0.03], 0.033),
                     f"{s}_lower_arm": ([0.17 * x, 1.02, -0.03], [0.2 * x, 0.8, -0.02], 0.035),
                     f"{s}_hand": ([0.2 * x, 0.8, -0.02], [0.2 * x, 0.74, -0.01], 0.026),
                     f"{s}_upper_leg": ([0.1 * x, 0.84, 0], [0.08 * x, 0.46, -0.03], 0.062),
                     f"{s}_lower_leg": ([0.08 * x, 0.46, -0.03], [0.07 * x, 0.08, -0.03], 0.05),
                     f"{s}_foot": ([0.07 * x, 0.08, -0.03], [0.07 * x, 0.02, 0.1], 0.04)})
    caps.update(extra_caps or {})
    e = {"pose_id": "tmp_test", "local_min": list(bounds[0]), "local_max": list(bounds[1]),
         "capsules": {n: {"a_local": a, "b_local": b, "radius_m": r} for n, (a, b, r) in caps.items()},
         "feet_local": {"left": [-0.07, 0, 0], "right": [0.07, 0, 0]} if feet else None,
         "legs": {"left": {"reached": True, "feet_on_floor": True}, "right": {"reached": True, "feet_on_floor": True}},
         "probe": {"anchor_position": [0.1, 0, 0.9], "note": "synthetic"}}
    return e


@pytest.fixture(scope="module")
def ctx():
    scene = load_scene(GEO)
    CB.apply_depth_validity(scene)
    return StandContext(scene, load_stand_model(MANIFEST), StandPolicy())


def pose_eval(ctx, anchor, entry, key_parts=("right_hand", "right_lower_arm")):
    from micut_place import pose_view as PV
    sp = ctx.evaluate("t", {}, anchor)
    probe = PC.PoseProbe.from_entry("k", entry)
    return sp, PC.evaluate(ctx, sp, probe, list(key_parts), PV.pose_model(ctx.model, entry, "t"))


# ------------------------------------------------------------------ 기준 포즈 vs 포즈별
def test_reference_box_and_pose_specific_are_reported_separately(ctx):
    """A: 기준 외형 상자는 벤치로 탈락. 포즈별 몸 캡슐은 통과, 외형 상자 접촉은 경고. 두 결과를 섞지 않는다."""
    sp, pe = pose_eval(ctx, A, slim_probe())
    assert sp["reasons"] == ["OBSTACLE_IN_ENVELOPE"] and "bench" in sp["checks"]["observed_obstacles"]["labels_in_envelope"]
    assert pe["check_mode"] == "pose_specific_probe"
    assert pe["reference"]["reasons"] == ["OBSTACLE_IN_ENVELOPE"]  # 기준 결과는 그대로 보존
    assert pe["checks"]["observed_obstacles"]["status"] == "pass_observed_points"
    assert pe["checks"]["observed_obstacles"]["envelope"].startswith("pose body capsules x14")
    assert pe["checks"]["appearance_box"]["status"] == "fail" and "APPEARANCE_BOX_CONTACT" in pe["warnings"]
    assert pe["checks"]["full_mesh_collision"]["status"] == "not_checked_before_render"
    assert pe["checks"]["unobserved_collision"]["status"] == "unknown"
    assert "PROBE_POSITION_REUSE" in pe["warnings"] and "leg IK" in pe["checks"]["probe"]["limitation"]
    assert pe["checks"]["probe"]["data"] == {"appearance_bounds": True, "body_capsules": 14, "foot_contacts": True,
                                             "ik_legs_report": True}
    assert pe["status"] == "eligible"


def test_pose_capsule_reaching_into_bench_is_rejected(ctx):
    """같은 위치라도 포즈의 몸 캡슐(뒤로 뻗은 팔)이 관측된 벤치에 닿으면 제외 (여유 거리는 서기 정책 그대로)."""
    reach_back = {"right_lower_arm": ([0.17, 1.02, -0.03], [0.2, 0.45, -0.6], 0.035),
                  "right_hand": ([0.2, 0.45, -0.6], [0.2, 0.42, -0.65], 0.026)}
    _, pe = pose_eval(ctx, A, slim_probe(reach_back))
    assert "BODY_CAPSULE_COLLISION" in pe["reasons"] and pe["status"] == "rejected"
    assert pe["checks"]["observed_obstacles"]["clearance_m"] == StandPolicy().obstacle_clearance_m


def test_missing_foot_contacts_leave_support_unknown(ctx):
    _, pe = pose_eval(ctx, A, slim_probe(feet=False))
    assert pe["checks"]["support"]["status"] == "unknown"
    assert "FOOT_SUPPORT_UNKNOWN" in pe["unknown"] and pe["status"] == "unknown"


def test_missing_probe_is_unknown_not_reference(ctx):
    sp = ctx.evaluate("t", {}, NEAR)
    pe = PC.evaluate(ctx, sp, None, [], None)
    assert pe["status"] == "unknown" and pe["unknown"] == ["POSE_PROBE_MISSING"]


def test_position_reasons_are_pose_independent(ctx):
    sp = ctx.evaluate("t", {}, np.array([-0.8, 0.0, 2.7]))  # E: 바닥 바벨 위
    _, pe = pose_eval(ctx, np.array([-0.8, 0.0, 2.7]), slim_probe())
    assert pe["status"] == "rejected" and set(pe["reasons"]) <= PC.ANCHOR_REASONS
    assert set(pe["reasons"]) == set(sp["reasons"]) & PC.ANCHOR_REASONS


# ------------------------------------------------------------------ 화면 판정
def test_full_in_frame_passes_as_full_body():
    v = FR.verdict("rendered", True, 1.0, ["right_hand"])
    assert v["verdict"] == "pass" and v["tier"] == "full_body" and v["parts"]["right_hand"]["state"] == "in_frame"


@pytest.mark.parametrize("part", ["head", "torso", "right_hand"])
def test_core_or_key_part_cropped_fails_even_above_95(part):
    states = {p: {"state": "in_frame"} for p in ("head", "torso", "right_hand", "right_lower_arm")}
    states[part] = {"state": "cropped"}
    v = FR.verdict("rendered", False, 0.99, ["right_hand", "right_lower_arm"], states)
    assert v["verdict"] == "fail" and f"PART_CROPPED:{part}" in v["reasons"]


def test_overall_fraction_threshold_95():
    ok = {p: {"state": "in_frame"} for p in ("head", "torso")}
    below = FR.verdict("rendered", False, 0.949, [], ok)
    above = FR.verdict("rendered", False, 0.95, [], ok)
    assert below["verdict"] == "fail" and "OVERALL_IN_FRAME_BELOW_95" in below["reasons"]
    assert above["verdict"] == "pass" and above["tier"] == "partial"
    assert above["overall"]["unit"].startswith("vertex count fraction")


def test_parts_without_reliable_data_are_unknown_not_pass():
    """캡슐 끝점이 모두 프레임 안이어도 부위 통과로 확정하지 않는다."""
    v = FR.verdict("rendered", False, 0.99, ["right_hand"], {"head": {"state": "unknown"}})
    assert v["verdict"] == "unknown" and "PART_UNKNOWN:head" in v["reasons"]
    assert FR.verdict("rendered", False, 0.99, None, {"head": {"state": "in_frame"},
                                                       "torso": {"state": "in_frame"}})["verdict"] == "unknown"


def test_capsule_endpoints_only_prove_cropping(ctx):
    sc = ctx.scene
    inside = {"head": {"a_world": [0.1, 1.3, 1.3], "b_world": [0.1, 1.45, 1.3]}}
    outside = {"head": {"a_world": [-3.0, 1.3, 1.3], "b_world": [-3.0, 1.45, 1.3]}}
    assert FR.capsule_part_states(inside, sc, ["head"])["head"]["state"] == "unknown"
    assert FR.capsule_part_states(outside, sc, ["head"])["head"]["state"] == "cropped"
    assert FR.capsule_part_states(None, sc, ["torso"])["torso"]["state"] == "unknown"


def test_small_far_character_fully_in_frame_passes(ctx):
    """멀리 있어 작게 보여도(이미지 높이의 40% 미만) 전신이 프레임 안이면 통과. 95% 는 화면 점유율이 아니다."""
    from micut_place import pose_view as PV
    m = PV.pose_model(ctx.model, slim_probe(), "t")
    f = ctx.facing_look_at_camera(FAR)
    fb = box_framing(ctx.scene, m, FAR, f)
    h = ctx.scene.size[1]
    assert fb["status"] == "guaranteed_in_frame" and (fb["bbox_px"]["max"][1] - fb["bbox_px"]["min"][1]) / h < 0.4
    v = FR.from_box(fb, ["right_hand"])
    assert v["verdict"] == "pass" and v["tier"] == "full_body"


def test_full_body_ranks_before_partial():
    def cand(cid, tier):
        fp = {"verdict": "pass", "tier": tier}
        return {"id": cid, "status": "eligible", "anchor_image_coord": [384],
                "checks": {"framing_box": {"status": "possibly_cropped"}, "framing_policy": fp,
                           "observed_obstacles": {"nearest_obstacle_gap_m": 1.0 if tier == "partial" else 0.1},
                           "support": {"nearest_suspicious_gap_m": 1.0}}}
    ranked = sorted([cand("p", "partial"), cand("f", "full_body")], key=lambda c: rank_key(c, 768))
    assert [c["id"] for c in ranked] == ["f", "p"]  # 장애물 여유가 더 커도 부분 잘림은 뒤
    pr = [{**cand("p", "partial"), "warnings": [], "checks": {**cand("p", "partial")["checks"]}},
          {**cand("f", "full_body"), "warnings": ["APPEARANCE_BOX_CONTACT"]}]
    assert [c["id"] for c in sorted(pr, key=lambda c: PC.rank_key(c, 768))] == ["f", "p"]


def test_box_mode_possibly_cropped_is_unknown_and_not_ranked(ctx):
    """상자 모드 possibly_cropped: 이전에는 eligible 이었지만 이제는 부위·비율을 몰라 unknown (선택 제외)."""
    cands = [ctx.evaluate(f"t{i}", {}, np.array([x, 0.0, z])) for i, (x, z) in enumerate([(0.5, 1.2), (0.0, 1.0)])]
    st = {c["checks"]["framing_box"]["status"]: c for c in cands}
    assert st["possibly_cropped"]["status"] == "unknown" and "FRAMING_UNKNOWN" in st["possibly_cropped"]["unknown"]
    assert st["guaranteed_in_frame"]["status"] == "eligible"


# ------------------------------------------------------------------ 렌더 후
def fake_render(tmp_path, ctx, *, full=True, vvf=1.0, head_world=None, pen_scene="empty", occluded=0.3):
    d = tmp_path / "render"
    d.mkdir(parents=True)
    a, f = NEAR, ctx.facing_look_at_camera(NEAR)
    e = slim_probe()
    segs = {n: {"a_local": c["a_local"], "b_local": c["b_local"], "radius_m": c["radius_m"],
                "a_world": PC.to_world(c["a_local"], a, f).tolist(), "b_world": PC.to_world(c["b_local"], a, f).tolist()}
            for n, c in e["capsules"].items()}
    if head_world:
        segs["head"].update(a_world=head_world, b_world=head_world)
    man = {"pose_id": "tmp_test", "anchor_position": a.tolist(), "facing_direction_geometry": f.tolist(),
           "normalized_local_bounds_m": {"min": e["local_min"], "max": e["local_max"]},
           "body_collision_proxy": {"segments": segs},
           "contacts": {"feet": {s: {"local": v} for s, v in e["feet_local"].items()}},
           "pose_report": {"legs": e["legs"], "airborne": False},
           "penetration_below_support": {"vertices": {"hair": 0, "skirt": 0, "body": 0}},
           "penetration_scene": None if pen_scene is None else (
               {"vertices": {}, "by_object_id": {}} if pen_scene == "empty"
               else {"vertices": {"hair": 12}, "by_object_id": {"5": 12}, "deepest_m": 0.03})}
    rep = {"status": "rendered" if full else "rendered_with_framing_warning",
           "projection": {"fully_in_frame": full, "visible_vertex_fraction": vvf}}
    (d / "model_manifest.json").write_text(json.dumps(man), encoding="utf-8")
    (d / "placement_report.json").write_text(json.dumps(rep), encoding="utf-8")
    fin = tmp_path / "final" / "result.json"
    fin.parent.mkdir()
    fin.write_text(json.dumps({"quality": {"occluded_fraction": occluded}}), encoding="utf-8")
    return d, fin


def test_render_verify_separates_cropping_from_object_occlusion(tmp_path, ctx):
    d, fin = fake_render(tmp_path, ctx, occluded=0.4)
    v = RV.verify(d, ctx.scene, ctx, ["right_hand"], None, fin)
    assert v["framing"]["verdict"] == "pass" and v["framing"]["stage"] == "rendered"
    assert v["occlusion_by_photo_objects"]["occluded_fraction"] == 0.4  # 기록만, 잘림 판정과 별개
    assert v["verdict"] == "pass_checked" and v["preserve_ik_applied"].startswith("unknown")


def test_render_verify_partial_crop_cases(tmp_path, ctx):
    d, fin = fake_render(tmp_path / "a", ctx, full=False, vvf=0.97, head_world=[-3.0, 1.4, 1.3])
    v = RV.verify(d, ctx.scene, ctx, [], None, fin)
    assert v["framing"]["verdict"] == "fail" and "PART_CROPPED:head" in v["framing"]["reasons"]
    d, fin = fake_render(tmp_path / "b", ctx, full=False, vvf=0.97)
    v = RV.verify(d, ctx.scene, ctx, [], None, fin)
    assert v["framing"]["verdict"] == "unknown" and v["verdict"] == "unknown"
    d, fin = fake_render(tmp_path / "c", ctx, full=False, vvf=0.90)
    assert RV.verify(d, ctx.scene, ctx, [], None, fin)["framing"]["verdict"] == "fail"


def test_render_verify_scene_penetration_not_run_is_not_pass(tmp_path, ctx):
    d, fin = fake_render(tmp_path / "a", ctx, pen_scene=None)
    v = RV.verify(d, ctx.scene, ctx, [], None, fin)
    assert v["scene_penetration"]["status"] == "not_run" and "SCENE_PENETRATION_NOT_RUN" in v["unknown"]
    assert v["verdict"] == "unknown"
    d, fin = fake_render(tmp_path / "b", ctx, pen_scene="hit")
    v = RV.verify(d, ctx.scene, ctx, [], None, fin)
    assert v["verdict"] == "fail" and "SCENE_PENETRATION" in v["fails"]


# ------------------------------------------------------------------ 변환기 표시·선택 실패
@pytest.mark.parametrize("extra, reason", [
    ({"ik_supported": False}, "IK_UNSUPPORTED_BY_CONVERTER"),
    ({"conversion": {"ok": False, "error": "x"}}, "CONVERSION_FAILED"),
    ({"conversion": {"status": "failed"}}, "CONVERSION_FAILED"),
    ({"conversion": {"note": "?"}}, "CONVERSION_STATUS_UNKNOWN"),
])
def test_converter_failure_or_ik_unsupported_is_skipped(tmp_path, extra, reason):
    doc = load(POSE)
    c = with_pose_ref(tmp_path, doc["candidates"][1], "gen_c1", workshop_entry("B01"))
    c.update(extra)
    doc["candidates"] = [c]
    code, sel, dec = run(tmp_path, doc, "--selector", "rule")
    cl = dec["pose_classification"][0]
    assert code == 1 and cl["status"] == "unsupported" and reason in cl["reasons"]
    assert cl["converter"]["fields"] == extra
    assert sel["error"]["kind"] == "unsupported"


def test_converter_ok_is_not_a_reason():
    assert CB.converter_status({"ik_supported": True, "conversion": {"ok": True}})["reasons"] == []
    assert CB.converter_status({}) is None


def test_pose_checks_without_probe_data_fail_as_insufficient_info(tmp_path):
    """포즈별 데이터가 없으면 기준 포즈 결과로 대신 선택하지 않고 판단 불가로 실패."""
    from micut_place import pose_view as PV
    doc = load(POSE)
    doc["candidates"] = [with_pose_ref(tmp_path, doc["candidates"][1], "gen_c1", workshop_entry("B01"))]
    b = tmp_path / "bounds.json"
    b.write_text(json.dumps({"schema": PV.BOUNDS_SCHEMA, "entries": {}}), encoding="utf-8")
    code, sel, dec = run(tmp_path, doc, "--selector", "rule", "--pose-bounds", str(b), "--pose-checks")
    assert code == 1 and sel["status"] == "failed"
    assert sel["error"]["code"] == "POSE_CHECKS_UNKNOWN" and sel["error"]["kind"] == "insufficient_info"
    assert dec["per_pose"]["c1"]["reasons"] == ["POSE_PROBE_MISSING"]


def test_pose_checks_cli_uses_probe_and_never_selects_unknown(tmp_path):
    """합성 탐색 결과(캡슐·발 포함)로 --pose-checks 실행: 선택지는 eligible 만, 기준 결과는 reference 로 남는다."""
    import hashlib
    from micut_place import pose_view as PV
    doc = load(POSE)
    c = with_pose_ref(tmp_path, doc["candidates"][1], "gen_c1", workshop_entry("B01"))
    doc["candidates"] = [c]
    sha = hashlib.sha256((tmp_path / "gen" / "gen_c1.json").read_bytes()).hexdigest()
    b = tmp_path / "bounds.json"
    b.write_text(json.dumps({"schema": PV.BOUNDS_SCHEMA, "entries": {f"pose_ref_sha256:{sha}": slim_probe()}}),
                 encoding="utf-8")
    code, sel, dec = run(tmp_path, doc, "--selector", "rule", "--pose-bounds", str(b), "--pose-checks")
    rec = load(tmp_path / "out" / "pose_checks.json")["poses"]["c1"]
    st = {e["id"]: e["status"] for e in rec["evaluations"]}
    assert code == 0 and sel["status"] == "selected"
    chosen = sel["placement_frame"]["spatial_candidate_id"]
    assert st[chosen] == "eligible"
    pc = sel["checks"]["pose_specific_checks"]
    assert pc["basis"].startswith("pose_specific_probe") and pc["framing_policy"]["verdict"] == "pass"
    assert pc["reference_status"]["check_mode"] == "box"
    sent = {o["id"] for o in dec["view"]["rank_after_view"]}
    assert all(st[i.split("|")[1]] == "eligible" for i in sent)
    # 기준 상자로 탈락했지만 포즈별로 통과한 중간 거리 위치가 평가 기록에 남는다 (A)
    a = next(e for e in rec["evaluations"] if e["id"] == "stand_c1_x+000_z+160")
    assert a["reference"]["status"] == "rejected" and a["status"] == "eligible"


# ------------------------------------------------------------------ 임시 pose_ref 입력 도구
def test_temp_pose_ref_input_records_link_and_hash(tmp_path):
    import hashlib
    import sys
    root = Path(__file__).resolve().parents[1]
    if not (root / "presets" / "baked" / "poses.json").is_file():
        pytest.skip("presets 사본 없음")
    sys.path.insert(0, str(root / "tools"))
    import build_temp_pose_ref_input as T
    assert T.main(["--source", str(POSE), "--presets", str(root / "presets"), "--combo-ref", "COL_V",
                   "--out", str(tmp_path)]) == 0
    d = load(tmp_path / "pose_candidates.json")
    link = d["_temporary_link"]["links"][0]
    assert link["pose_id"] == "tmp_COL_V_v065" and link["pose_id_origin"].startswith("temporary")
    assert link["combo_replaced"] is True  # 원본 후보(0.6.0) combo 와 다름을 기록
    body = (tmp_path / link["pose_ref"]).read_bytes()
    assert hashlib.sha256(body).hexdigest() == link["pose_ref_sha256"]
    assert d["candidates"][0]["pose_ref"] == link["pose_ref"] and "converter" in d["_temporary_link"]


def test_sit_policy_uses_common_framing_and_rejects_legacy_keys(tmp_path):
    """착석 경로도 공통 화면 기준: 이전 allow_crop 키는 거부, 순위 첫 키는 화면 단계(전신 우선)."""
    from micut_place import sit as S
    p = tmp_path / "sit_pol.json"
    p.write_text('{"allow_crop": true, "min_visible_vertex_fraction": 0.5}', encoding="utf-8")
    with pytest.raises(ValueError, match="공통 화면 판정"):
        S.SitPolicy.from_file(p)

    def cand(cid, tier):
        return {"id": cid, "status": "eligible", "anchor_image_coord": [384], "facing_camera_dot": 1.0,
                "checks": {"framing_mesh": {"status": "in_frame" if tier == "full_body" else "cropped",
                                            "visible_vertex_fraction": 1.0},
                           "framing_policy": {"verdict": "pass", "tier": tier},
                           "observed_obstacles": {"nearest_obstacle_gap_m": 0.3 if tier == "partial" else 0.0}}}
    ranked = S.rank([cand("p", "partial"), cand("f", "full_body")], 768)
    assert [c["id"] for c in ranked] == ["f", "p"]
