"""포즈 × 위치 (실험): 포즈별 외형 상자 화면 판정, 위치 다양화, 선택지 내보내기.

실제 입력: data/chair2_v5 기하, chair2 포즈 후보 파일. pose_ref 파일·포즈별 상자(pose_bounds)는 테스트용 합성값이다.
렌더는 실행하지 않는다 (node 가 있으면 IK 렌더 전 검사까지).
"""
import copy
import json
import math

import pytest

from micut_place import pose_view as PV
from test_combo import (GEO, POSE, load, needs_node, render_req, run, with_pose_ref, workshop_entry)  # noqa: F401

NARROW = {"local_min": [-0.32, 0.0, -0.25], "local_max": [0.32, 1.57, 0.15]}
WIDE = {"local_min": [-0.60, 0.0, -0.25], "local_max": [0.60, 1.57, 0.16]}


def bounds_file(tmp_path, cand_files: dict) -> str:
    """합성 pose_bounds: {pose_ref 파일 경로: 상자}."""
    import hashlib
    entries = {}
    for f, b in cand_files.items():
        sha = hashlib.sha256(f.read_bytes()).hexdigest()
        entries[f"pose_ref_sha256:{sha}"] = {**b, "probe": {"note": "synthetic test bounds"}}
    p = tmp_path / "pose_bounds.json"
    p.write_text(json.dumps({"schema": PV.BOUNDS_SCHEMA, "entries": entries}), encoding="utf-8")
    return str(p)


def two_pose_doc(tmp_path):
    doc = load(POSE)
    c1 = with_pose_ref(tmp_path, doc["candidates"][1], "gen_c1", workshop_entry("B01"))
    wide = workshop_entry("B01")
    wide["name"] = "wide test pose"  # 내용이 달라야 해시(상자 키)가 다르다
    c4 = with_pose_ref(tmp_path, doc["candidates"][4], "gen_c4", wide)
    doc["candidates"] = [c1, c4]
    return doc


# ------------------------------------------------------------------ 단위
def test_diversify_prefers_new_cells_and_keeps_separation():
    pol = copy.deepcopy(PV.DEFAULT_POLICY)
    mk = lambda i, x, z, cell, s: {"id": i, "anchor_world_m": [x, 0, z], "cell": cell, "score": {"total": s}}
    entries = [mk("a", 0.0, 1.0, ("near", "center"), 0.0), mk("b", 0.1, 1.0, ("near", "center"), 0.1),
               mk("c", 0.3, 1.0, ("near", "right"), 0.2), mk("d", -1.5, 3.2, ("far", "left"), 0.9),
               mk("e", -0.6, 1.0, ("near", "left"), 0.5)]
    picks, log = PV.diversify(entries, pol)
    assert [p["id"] for p in picks] == ["a", "e", "d"]  # c 는 a 와 0.3 m (0.5 m 미만) → 제외, b 도 마찬가지
    for i, p in enumerate(picks):
        for q in picks[i + 1:]:
            assert math.hypot(p["anchor_world_m"][0] - q["anchor_world_m"][0],
                              p["anchor_world_m"][2] - q["anchor_world_m"][2]) >= pol["min_separation_m"]
    pol["positions_per_pose"] = 5
    picks, log = PV.diversify(entries, pol)
    assert len(picks) == 3 and "only" in log[-1]["note"]  # 강제로 채우지 않음


def test_view_score_partial_crop_is_not_rejection():
    pol = PV.DEFAULT_POLICY
    m = {"pose_framing": {"status": "certainly_cropped"}, "height_ratio_full": 0.5, "foot_margin_ratio": 0.2,
         "foot_margin_warning": False, "object_bbox_overlap": {}, "obstacle_gap_m": 0.3}
    s = PV.view_score(m, pol)
    assert s["terms"]["crop"] == 1.0 and s["terms"]["height_band"] == 0.0 and isinstance(s["total"], float)
    unknown = PV.view_score({**m, "pose_framing": {"status": "unknown"}, "height_ratio_full": None}, pol)
    assert unknown["terms"]["crop"] == pol["crop_penalty"]["unknown"]


def test_policy_override_rejects_unknown_keys(tmp_path):
    p = tmp_path / "pol.json"
    p.write_text(json.dumps({"min_separation_m": 0.8, "weights": {"crop": 2.0}}), encoding="utf-8")
    pol = PV.load_policy(p)
    assert pol["min_separation_m"] == 0.8 and pol["weights"]["crop"] == 2.0 and pol["weights"]["height_band"] == 2.0
    p.write_text(json.dumps({"nope": 1}), encoding="utf-8")
    with pytest.raises(ValueError):
        PV.load_policy(p)


# ------------------------------------------------------------------ 기존 1위치 모드: 기준 포즈 판정을 포즈 판정으로 쓰지 않음
@needs_node
def test_single_mode_marks_pose_framing_unknown(tmp_path):
    doc = load(POSE)
    doc["candidates"] = [with_pose_ref(tmp_path, doc["candidates"][4], "gen_c4", workshop_entry("B01"))]
    code, sel, _ = run(tmp_path, doc, "--selector", "rule")
    ch = sel["checks"]
    assert code == 0 and ch["reference_shape_checks"]["framing_box"] == "guaranteed_in_frame"
    assert ch["pose_specific_framing"]["status"] == "unknown" and "status_by_check" not in ch
    req_dir = tmp_path / "out" / "render_input"
    assert sel["render_request"]["check"]["scene_files"]["missing"] == []
    for name in ("depth.npy", "masks.png", "depth_validity.png"):
        assert (req_dir / name).read_bytes() == (GEO / name).read_bytes()


# ------------------------------------------------------------------ 포즈 × 위치
@needs_node
def test_view_mode_with_pose_bounds(tmp_path):
    doc = two_pose_doc(tmp_path)
    bf = bounds_file(tmp_path, {tmp_path / "gen" / "gen_c1.json": NARROW, tmp_path / "gen" / "gen_c4.json": WIDE})
    code, sel, dec = run(tmp_path, doc, "--selector", "rule", "--positions-per-pose", "3", "--pose-bounds", bf,
                         "--export-options")
    assert code == 0
    v = dec["view"]
    assert v["options_total"] <= 6 and v["options_sent_limit"] == 12
    assert v["rank_before_single_position"] and v["rank_after_view"]
    for cid in ("c1", "c4"):
        pp = dec["per_pose"][cid]
        assert pp["pose_bounds"] == "available" and 1 <= pp["selected_positions"] <= 3
        assert pp["eligible_positions"] == dec["spatial_pools"]["stand"]["summary"]["eligible"]
        assert sum(pp["eligible_by_cell"].values()) == pp["eligible_positions"]
    ex = dec["options_export"]
    assert len(ex) == v["options_total"] and all(r["render_input_check"] == "pass" for r in ex)
    by_pose = {}
    for r in ex:
        o = load(f"{r['dir']}/placement_selection.json")
        pv = o["checks"]["pose_view"]
        assert pv["pose_framing"]["method"].startswith("pose-specific appearance box")
        assert pv["part_visibility"].startswith("unknown") and pv["height_ratio_full"] > 0
        assert pv["full_bbox_px"] and pv["clipped_bbox_px"]
        by_pose.setdefault(o["pose_candidate"]["candidate_id"], []).append((o["placement"]["anchor_position"], pv))
    for pts in by_pose.values():  # 같은 포즈의 위치는 0.5 m 이상 떨어짐
        for i, (a, _) in enumerate(pts):
            for b, _ in pts[i + 1:]:
                assert math.hypot(a[0] - b[0], a[2] - b[2]) >= 0.5
    # 같은 위치라면 넓은 포즈(c4)의 예측 bbox 가 더 넓다
    same = {tuple(a): pv for a, pv in by_pose["c1"]}
    for a, pv in by_pose["c4"]:
        if tuple(a) in same:
            w4 = pv["full_bbox_px"]["max"][0] - pv["full_bbox_px"]["min"][0]
            w1 = same[tuple(a)]["full_bbox_px"]["max"][0] - same[tuple(a)]["full_bbox_px"]["min"][0]
            assert w4 > w1


@needs_node
def test_view_mode_without_bounds_is_unknown(tmp_path):
    doc = two_pose_doc(tmp_path)
    code, sel, dec = run(tmp_path, doc, "--selector", "rule", "--positions-per-pose", "2")
    assert code == 0 and dec["per_pose"]["c1"]["pose_bounds"] == "missing"
    assert sel["checks"]["pose_specific_framing"] == {"status": "unknown", "reason": "POSE_BOUNDS_MISSING"}
    assert sel["checks"]["pose_view"]["height_ratio_full"] is None


@needs_node
def test_view_mode_jev_request_and_fallback(tmp_path):
    doc = two_pose_doc(tmp_path)
    bf = bounds_file(tmp_path, {tmp_path / "gen" / "gen_c1.json": NARROW, tmp_path / "gen" / "gen_c4.json": WIDE})
    m = tmp_path / "mock.json"
    m.write_text(json.dumps({"answers": {"pose_and_position_view": {"type": "choice", "choice": "B",
                                                                    "confidence": 0.7}}}), encoding="utf-8")
    code, sel, dec = run(tmp_path, doc, "--selector", "jev", "--jev-mock", str(m), "--positions-per-pose", "3",
                         "--pose-bounds", bf)
    jev = dec["selection"]["jev"]
    q = jev["request"]["questions"]["pose_and_position_view"]
    assert code == 0 and sel["placement"]["selection"] == "jev" and "at least 95% of the character" in q["instructions"]
    assert "Partial cropping" not in q["instructions"]  # 핵심 부위(손짓) 잘림 허용 문구는 새 기준과 맞지 않아 제거
    body = json.dumps(jev["request"], ensure_ascii=False)
    assert "not images" in body and "stand_c1" not in body and "gen_c" not in body
    for v in sel["placement"]["anchor_position"]:
        assert f"[{v}" not in body
    m.write_text(json.dumps({"__raise__": "TIMEOUT"}), encoding="utf-8")
    code, sel2, dec2 = run(tmp_path, doc, "--selector", "jev", "--jev-mock", str(m), "--positions-per-pose", "3",
                           "--pose-bounds", bf, name="out2")
    assert code == 0 and sel2["placement"]["selection"] == "rule_fallback"
    assert dec2["selection"]["combo_id"] == dec2["view"]["rank_after_view"][0]["id"]
