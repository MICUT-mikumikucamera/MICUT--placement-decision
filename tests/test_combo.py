"""포즈 후보 × geometry.v5 조합 선택 (micut_place combo).

실제 입력: data/chair2_v5 (depth/pipeline.py 로 만든 chair2.jpg 의 geometry.v5) +
          data/chair2_v5_pose/pose_candidates.json (같은 기하로 포즈 쪽 candidates.py --solo 실행 결과) +
          poses/ (IK 등록 포즈, v0.6.5).
그 밖의 포즈 후보·기하 변형, pose_ref 파일(최소 작업창 항목), combo 해시를 넣은 등록 폴더 사본은
이 파일 안에서 만든 테스트용 합성 입력이다 (실제 통합 결과 아님). 렌더는 실행하지 않는다.
"""
import copy
import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from micut_place import combo_hash as CH
from micut_place.__main__ import main

ROOT = Path(__file__).resolve().parents[1]
GEO = ROOT / "data" / "chair2_v5"
POSE = ROOT / "data" / "chair2_v5_pose" / "pose_candidates.json"
EXAMPLE = ROOT / "human" / "examples" / "pose_candidates.example.json"
MANIFEST = ROOT / "data" / "stand_model_manifest.json"
SIT_SHAPE = ROOT / "data" / "chair2" / "sit_shape.npz"
SIT_MAN = ROOT / "data" / "chair2" / "sit_shape_manifest.json"
POSES = ROOT / "poses"
RESULT_PLACEMENT_KEYS = {"action", "pose_id", "anchor_type", "anchor_position", "facing_direction",
                         "support_candidate_id", "selection"}  # micut.result/0.1 placement (tools/finalize.py)

pytestmark = pytest.mark.skipif(not (GEO.is_dir() and POSE.is_file() and EXAMPLE.is_file()),
                                reason="chair2 v5 입력 또는 포즈 예시 없음")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node 없음 (IK 입력 검사 불가)")


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


MODEL_SHA = load(POSES / "COL_V.json")["source"]["model_sha256"]


def sit_candidate(cid="c5", rng=(0.38, 0.52), seat_ids=(5,)):
    """포즈 쪽 예시의 B05 따라하기 후보(다른 사진에서 만든 것)를 복사한 테스트용 후보."""
    c = copy.deepcopy(load(EXAMPLE)["candidates"][1])
    assert c["combo"]["base"]["id"] == "B05" and c["preserve"]
    c["candidate_id"] = cid
    c["requires"]["seat_height_m"] = list(rng)
    if seat_ids is None:
        c["requires"].pop("seat_ids")
    else:
        c["requires"]["seat_ids"] = list(seat_ids)
    return c


def run(tmp_path, pose_doc, *extra, geo=GEO, name="out", registry=None):
    pp = tmp_path / f"{name}_pose.json"
    pp.write_text(json.dumps(pose_doc, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / name
    reg = ["--pose-registry", str(registry)] if registry else []
    code = main(["combo", "--input-dir", str(geo), "--pose-candidates", str(pp), "--manifest", str(MANIFEST),
                 "--out", str(out), *reg, *extra])
    sel = load(out / "placement_selection.json") if (out / "placement_selection.json").exists() else None
    dec = load(out / "decision.json") if (out / "decision.json").exists() else None
    return code, sel, dec


def render_req(tmp_path, name="out"):
    f = tmp_path / name / "render_input" / "placement.json"
    return load(f) if f.exists() else None


def hashed_registry(tmp_path, combos: dict, rule=CH.RULE):
    """합성: poses/ 사본에 combo 해시(제안 필드 source.combo_sha256)를 넣은 등록 폴더."""
    reg = tmp_path / "registry"
    if not reg.exists():
        shutil.copytree(POSES, reg)
    for ref, combo in combos.items():
        f = reg / f"{ref}.json"
        d = load(f)
        d["source"]["combo_sha256"] = CH.combo_sha256(combo)
        d["source"]["combo_hash_rule"] = rule
        f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return reg


def real_registry(tmp_path):
    """chair2 실제 후보(c1~c4)의 combo 해시를 같은 이름의 등록 포즈에 넣은 합성 등록 폴더."""
    return hashed_registry(tmp_path, {c["combo_ref"]: c["combo"] for c in load(POSE)["candidates"]
                                      if c["combo_ref"] != "MV09"})


def workshop_entry(base="B01", params=None, model=None, bad_quat=False):
    """합성: IK 테스트(tests/preset_pose.test.mjs)와 같은 최소 작업창 export 항목."""
    q = [0, 0, 0.5, 0.5] if bad_quat else [0, 0, 0.7071068, 0.7071068]
    return {"name": "test pose",
            "root_transform": {"position": [0, 0.001, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]},
            "raw_bone_transforms": [{"name": "Head", "position": [0, 0.1, 0], "rotation": q, "scale": [1, 1, 1]}],
            "mesh_morphs": [{"weights": {"smile": 0.5}}],
            "combo": {"modelSha256": model or MODEL_SHA, "version": "0.6.5",
                      "base": {"id": base, "params": params or {}}, "gaze": {"target": "camera"}},
            "status": "ok", "notices": []}


def with_pose_ref(tmp_path, cand, pose_id, entry=None, rel=None):
    """후보에 pose_ref(제안 필드)와 pose_id 를 붙이고 파일을 pose_candidates.json 옆 gen/ 에 쓴다."""
    c = copy.deepcopy(cand)
    rel = rel or f"gen/{pose_id}.json"
    if entry is not None:
        f = tmp_path / "gen" / f"{pose_id}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(entry), encoding="utf-8")
    c["pose_ref"] = rel
    if pose_id is not None:
        c["pose_id"] = pose_id
    return c


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    """실제 입력 + 실제 등록 폴더(poses/, combo 해시 없음) — 지금 저장소 상태의 실제 결과."""
    return run(tmp_path_factory.mktemp("real"), load(POSE), "--selector", "rule")


@pytest.fixture(scope="module")
def hashed(tmp_path_factory):
    """실제 입력 + 합성 등록 폴더(같은 이름 등록 포즈에 후보 combo 해시를 넣음)."""
    tmp = tmp_path_factory.mktemp("hashed")
    reg = real_registry(tmp)
    return (*run(tmp, load(POSE), "--selector", "rule", registry=reg), tmp, reg)


# ------------------------------------------------------------------ 실제 입력 (현재 등록 폴더)
def test_real_inputs_have_no_verified_pose_source(real):
    code, sel, dec = real
    assert code == 1 and sel["status"] == "failed" and sel["placement"] is None
    assert sel["error"]["code"] == "NO_VERIFIED_POSE_SOURCE" and sel["error"]["kind"] == "unsupported"
    assert sel["render_request"]["allowed"] is False and sel["render_request"]["render_input"] is None
    cls = {c["candidate_id"]: c for c in dec["pose_classification"]}
    assert "UNSUPPORTED_REQUIREMENT" in cls["c0"]["reasons"]  # 벽 기대기: 배치 미구현
    for cid in ("c1", "c2", "c3", "c4"):  # 이름이 같은 등록 포즈는 있지만 해시가 없음 → 대응하지 않음
        assert cls[cid]["status"] == "unsupported" and cls[cid]["reasons"] == ["REGISTRY_COMBO_HASH_MISSING"]
        assert dec["pose_sources"][cid]["pose_id"] is None and dec["pose_sources"][cid]["kind"] == "registered"
    assert dec["pairing"]["status"] == "unverified" and dec["depth_validity"]["status"] == "applied"


def test_real_inputs_write_no_render_input(real, tmp_path):
    code, _, _ = run(tmp_path, load(POSE), "--selector", "rule")
    assert code == 1 and render_req(tmp_path) is None


# ------------------------------------------------------------------ 등록 포즈 (combo 해시 일치, 합성 등록 폴더)
@needs_node
def test_registered_pose_used_only_with_matching_hash(hashed):
    code, sel, dec, tmp, _ = hashed
    assert code == 0 and sel["status"] == "selected" and sel["error"] is None
    p = sel["placement"]
    assert set(p) == RESULT_PLACEMENT_KEYS and p["pose_id"] == "COL_V" and p["action"] == "stand"
    assert p["anchor_type"] == "feet_center_on_ground" and p["anchor_position"][1] == 0.0
    assert abs(np.hypot(p["facing_direction"][0], p["facing_direction"][2]) - 1) < 1e-3
    src = sel["pose_source"]
    assert src["kind"] == "registered" and src["status"] == "ready"
    assert src["candidate_combo_sha256"] == src["registry_combo_sha256"]
    rr = sel["render_request"]
    assert rr["allowed"] is True and rr["render_input"] == "render_input/placement.json"
    assert rr["check"]["ik_input_check"]["ok"] and rr["check"]["ik_input_check"]["pose_kind"] == "registered"
    assert rr["check"]["render_status"] == "not_run_by_placement"
    req = render_req(tmp)
    assert req["pose_id"] == "COL_V" and "pose_ref" not in req and req["preserve"] == []
    assert req["anchor_position"] == p["anchor_position"] and req["facing_rule"] == "look_at_camera"
    assert not {"image", "quality", "timing_s", "status"} & set(req)
    assert not {"image", "quality", "timing_s"} & set(sel)
    assert sel["pose_candidate"] == {c["candidate_id"]: c for c in load(POSE)["candidates"]}["c1"]


@pytest.mark.parametrize("case", ["hash_mismatch", "rule_mismatch", "not_registered"])
def test_registered_pose_not_used_without_hash_match(tmp_path, case):
    doc = load(POSE)
    c = copy.deepcopy(doc["candidates"][1])
    other = copy.deepcopy(c["combo"])
    other["fingers"]["right"]["params"]["vSpread"] = 28.5  # 값이 다른 조합
    reg = hashed_registry(tmp_path, {"COL_V": other if case == "hash_mismatch" else c["combo"]},
                          rule="other-rule" if case == "rule_mismatch" else CH.RULE)
    if case == "not_registered":
        c["combo_ref"] = "NOT_REGISTERED_X"
    doc["candidates"] = [c]
    code, sel, dec = run(tmp_path, doc, "--selector", "rule", registry=reg)
    want = {"hash_mismatch": "COMBO_HASH_MISMATCH", "rule_mismatch": "REGISTRY_COMBO_HASH_RULE_MISMATCH",
            "not_registered": "NO_REGISTERED_POSE"}[case]
    assert code == 1 and sel["error"]["code"] == "NO_VERIFIED_POSE_SOURCE"
    assert dec["pose_sources"]["c1"]["reasons"] == [want] and render_req(tmp_path) is None


def test_candidate_without_any_pose_source_is_unsupported(tmp_path):
    doc = load(POSE)
    c = copy.deepcopy(doc["candidates"][1])
    c.pop("combo_ref")
    doc["candidates"] = [c]
    code, sel, dec = run(tmp_path, doc, "--selector", "rule")
    assert code == 1 and sel["error"]["code"] == "NO_VERIFIED_POSE_SOURCE"
    assert dec["pose_sources"]["c1"]["reasons"] == ["NO_POSE_SOURCE"] and render_req(tmp_path) is None


# ------------------------------------------------------------------ pose_ref (합성 작업창 항목)
@needs_node
def test_pose_ref_copied_and_checked_relative_to_placement(tmp_path):
    doc = load(POSE)
    c = with_pose_ref(tmp_path, doc["candidates"][1], "gen_c1", workshop_entry("B01"))
    doc["candidates"] = [c]
    code, sel, _ = run(tmp_path, doc, "--selector", "rule")
    assert code == 0 and sel["placement"]["pose_id"] == "gen_c1" and sel["render_request"]["allowed"] is True
    req = render_req(tmp_path)
    assert req["pose_id"] == "gen_c1" and req["pose_ref"] == "poses_runtime/gen_c1.json"
    copied = tmp_path / "out" / "render_input" / req["pose_ref"]
    assert copied.read_bytes() == (tmp_path / "gen" / "gen_c1.json").read_bytes()
    chk = sel["render_request"]["check"]["ik_input_check"]
    assert chk["ok"] and chk["pose_kind"] == "pose_ref"
    assert chk["pose_ref_sha256"] == sel["pose_source"]["source_sha256"]
    assert sel["pose_source"]["render_input_pose_ref"] == req["pose_ref"]
    assert sel["pose_candidate"]["pose_ref"] == "gen/gen_c1.json"  # 원본 후보는 그대로


@needs_node
@pytest.mark.parametrize("case, want", [
    ("missing_file", "POSE_REF_FILE_NOT_FOUND"),
    ("absolute", "POSE_REF_NOT_RELATIVE"),
    ("outside", "POSE_REF_OUTSIDE_BASE"),
    ("not_json", "POSE_REF_NOT_JSON"),
    ("no_pose_id", "POSE_REF_WITHOUT_POSE_ID"),
    ("registered_id", "POSE_ID_IS_REGISTERED"),
    ("base_mismatch", "POSE_REF_BASE_MISMATCH"),
    ("bad_quaternion", "POSE_REF_REJECTED_BY_IK"),
    ("model_mismatch", "POSE_REF_MODEL_MISMATCH"),
])
def test_bad_pose_ref_is_unsupported_without_fallback(tmp_path, case, want):
    """pose_ref 가 잘못되면 미지원. combo 해시가 맞는 등록 포즈가 있어도 대신 쓰지 않는다."""
    doc = load(POSE)
    base = doc["candidates"][1]
    reg = hashed_registry(tmp_path, {"COL_V": base["combo"]})
    entry, pid, rel = workshop_entry("B01"), "gen_c1", None
    if case == "missing_file":
        entry = None
    elif case == "absolute":
        rel = str((tmp_path / "gen" / "gen_c1.json").resolve())
    elif case == "outside":
        (tmp_path.parent / f"outside_{tmp_path.name}.json").write_text(json.dumps(entry), encoding="utf-8")
        rel, entry = f"../outside_{tmp_path.name}.json", None
    elif case == "not_json":
        (tmp_path / "gen").mkdir()
        (tmp_path / "gen" / "gen_c1.txt").write_text(json.dumps(entry), encoding="utf-8")
        rel, entry = "gen/gen_c1.txt", None
    elif case == "no_pose_id":
        pid = None
        (tmp_path / "gen").mkdir()
        (tmp_path / "gen" / "x.json").write_text(json.dumps(entry), encoding="utf-8")
        rel, entry = "gen/x.json", None
    elif case == "registered_id":
        pid = "COL_V"
    elif case == "base_mismatch":
        entry = workshop_entry("B02")
    elif case == "bad_quaternion":
        entry = workshop_entry("B01", bad_quat=True)
    elif case == "model_mismatch":
        entry = workshop_entry("B01", model="0" * 64)
    doc["candidates"] = [with_pose_ref(tmp_path, base, pid, entry, rel)]
    code, sel, dec = run(tmp_path, doc, "--selector", "rule", registry=reg)
    assert code == 1 and sel["error"]["code"] == "NO_VERIFIED_POSE_SOURCE"
    assert want in dec["pose_sources"]["c1"]["reasons"] and dec["pose_sources"]["c1"]["pose_id"] is None
    assert render_req(tmp_path) is None


# ------------------------------------------------------------------ 착석·preserve
@needs_node
def test_sit_pose_ref_with_preserve_verbatim_and_seat_ranges(tmp_path):
    doc = load(POSE)
    c = with_pose_ref(tmp_path, sit_candidate(), "gen_c5", workshop_entry("B05", {"seatHeight": 0.45}))
    doc["candidates"] = [c]
    code, sel, dec = run(tmp_path, doc, "--selector", "rule", "--sit-shape", str(SIT_SHAPE),
                         "--sit-shape-manifest", str(SIT_MAN))
    assert code == 0
    p = sel["placement"]
    assert p["action"] == "sit" and p["anchor_type"] == "pelvis_seat_contact" and p["support_candidate_id"] == 5
    assert p["pose_id"] == "gen_c5" and sel["placement_frame"]["support_surface_id"] == "seat_5"
    req = render_req(tmp_path)
    assert req["preserve"] == c["preserve"] == [{"side": "left", "part": "fingers", "gesture": "peace"}]
    assert req["facing_rule"] == "world_direction" and req["anchor_position"][1] == p["anchor_position"][1]
    pv = sel["preserve"]
    assert pv["passed_to_placement_json"] is True and pv["value"] == c["preserve"]
    assert pv["ik_applied"].startswith("unknown") and pv["ik_report"] is None
    rng = sel["pose_source"]["seat_height_ranges"]
    assert rng["pose_candidate_requires"] == [0.38, 0.52] and rng["ik_accepts"] == [0.3, 0.6]
    assert rng["used"] == [0.38, 0.52] and rng["mismatch"] is True
    assert 0.38 <= p["anchor_position"][1] <= 0.52
    assert sel["pose_candidate"] == c


@needs_node
def test_preserve_not_invented_when_absent(tmp_path):
    doc = load(POSE)
    c = with_pose_ref(tmp_path, doc["candidates"][1], "gen_c1", workshop_entry("B01"))
    c.pop("preserve")
    doc["candidates"] = [c]
    code, sel, _ = run(tmp_path, doc, "--selector", "rule")
    assert code == 0 and "preserve" not in render_req(tmp_path)
    assert sel["preserve"]["present_in_candidate"] is False and sel["preserve"]["passed_to_placement_json"] is False


@needs_node
@pytest.mark.parametrize("rng, code_want, reason", [((0.55, 0.60), "NO_VALID_PLACEMENT", None),
                                                    ((0.61, 0.70), "NO_VERIFIED_POSE_SOURCE", "SEAT_RANGE_NO_OVERLAP")])
def test_seat_range_intersection(tmp_path, rng, code_want, reason):
    doc = load(POSE)
    c = with_pose_ref(tmp_path, sit_candidate(rng=rng, seat_ids=None), "gen_c5", workshop_entry("B05"))
    doc["candidates"] = [c]
    code, sel, dec = run(tmp_path, doc, "--selector", "rule")
    assert code == 1 and sel["error"]["code"] == code_want
    if reason:
        assert reason in dec["pose_sources"]["c5"]["reasons"]
    else:  # 교집합 [0.55, 0.60] 안에 관측 좌판(0.435 m) 없음
        assert sel["error"]["kind"] == "requirement_unmet"
        assert dec["per_pose"]["c5"]["reasons"] == ["NO_OBSERVED_SEAT_IN_RANGE"]


def test_unsupported_environment_only(tmp_path):
    doc = load(POSE)
    air = copy.deepcopy(doc["candidates"][1])
    air["candidate_id"], air["combo"]["base"]["id"], air["requires"] = "cA", "B13", {"environment": []}
    high = copy.deepcopy(doc["candidates"][1])
    high["candidate_id"], high["combo"]["base"]["id"] = "cB", "B07"
    high["requires"] = {"environment": ["seat"], "seat_height_m": [0.62, 0.82]}
    doc["candidates"] = [doc["candidates"][0], air, high]  # 벽 기대기, 공중, 높은 좌석
    code, sel, dec = run(tmp_path, doc, "--selector", "rule")
    assert code == 1 and sel["error"]["code"] == "NO_SUPPORTED_POSE" and sel["error"]["kind"] == "unsupported"
    assert {c["candidate_id"]: c["reasons"] for c in dec["pose_classification"]}["cA"] == ["UNSUPPORTED_BASE"]


def test_requires_inconsistent_with_base_rejected(tmp_path):
    doc = load(POSE)
    c = copy.deepcopy(doc["candidates"][1])
    c["requires"] = {"environment": ["floor", "seat"]}  # B01 인데 좌석 요구
    doc["candidates"] = [c]
    code, sel, dec = run(tmp_path, doc, "--selector", "rule")
    assert code == 1 and "REQUIRES_BASE_MISMATCH" in dec["pose_classification"][0]["reasons"]


@needs_node
def test_inferred_only_seat_not_used(tmp_path):
    """관측 좌석을 지우고 추정 면만 남긴 기하 변형: 추정 면은 지지면으로 쓰지 않는다."""
    geo = tmp_path / "geo"
    shutil.copytree(GEO, geo)
    info = load(geo / "spatial_info.json")
    seat = info["candidates"]["seats"].pop()
    cand = np.array(Image.open(geo / "candidates.png"))
    cand[cand == seat["id"]] = 0
    Image.fromarray(cand).save(geo / "candidates.png")
    info["surfaces"] = [s for s in info["surfaces"] if s["kind"] != "seat"]
    info["inferred_surfaces"] = [{"id": "hidden_seat_5_6", "kind": "seat", "object_id": 5,
                                  "center_world": [-0.3, 0.435, 1.9], "evidence": "inferred",
                                  "usable_for_contact": False}]
    (geo / "spatial_info.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    doc = load(POSE)
    doc["scene"]["tags"] = ["wall"]
    doc["candidates"] = [with_pose_ref(tmp_path, sit_candidate(seat_ids=None), "gen_c5", workshop_entry("B05"))]
    code, sel, dec = run(tmp_path, doc, "--selector", "rule", geo=geo)
    assert code == 1 and sel["error"]["kind"] == "requirement_unmet"
    assert dec["geometry_v5"]["inferred_surfaces"][0]["used_as_support"] is False
    assert dec["spatial_pools"]["sit[0.38,0.52]"]["observed_seats"] == []


# ------------------------------------------------------------------ 렌더 입력 정리·검사
def test_stale_render_input_removed(tmp_path):
    ri = tmp_path / "out" / "render_input"
    (ri / "poses_runtime").mkdir(parents=True)
    (ri / "placement.json").write_text('{"pose_id": "stand_default"}', encoding="utf-8")
    (ri / "spatial_info.json").write_text("{}", encoding="utf-8")
    (ri / "poses_runtime" / "old.json").write_text("{}", encoding="utf-8")
    code, _, dec = run(tmp_path, load(POSE), "--selector", "rule")
    assert code == 1 and not (ri / "placement.json").exists() and not (ri / "poses_runtime").exists()
    assert len(dec["removed_stale_render_input"]) == 3


@needs_node
def test_render_guard_detects_violations(hashed, tmp_path):
    from micut_place import combo as CB
    _, sel, _, tmp, _ = hashed
    out = tmp / "out"
    assert CB.render_guard_violations(sel, out) == []
    for mutate in (lambda d: d["placement"].__setitem__("pose_id", "COL_WAVE"),
                   lambda d: d["pose_source"].__setitem__("registry_combo_sha256", None),
                   lambda d: d["pose_source"].__setitem__("status", "unsupported"),
                   lambda d: d["render_request"]["check"].__setitem__("status", "fail"),
                   lambda d: d["pose_candidate"].__setitem__("preserve", [{"part": "x"}])):
        d = copy.deepcopy(sel)
        mutate(d)
        assert CB.render_guard_violations(d, out)
    closed = copy.deepcopy(sel)
    closed["render_request"]["allowed"] = False
    assert CB.render_guard_violations(closed, out)          # 닫혔는데 render_input·pose_id 남음
    assert CB.render_guard_violations(sel, tmp_path)        # 열렸는데 render_input 없음


def test_selection_file_is_not_a_render_placement(real):
    from micut_ik.contracts import ContractError, Placement
    _, sel, _ = real
    with pytest.raises(ContractError):
        Placement.parse(sel)


# ------------------------------------------------------------------ 후보 없음·입력 불일치
def test_empty_pose_candidates(tmp_path):
    doc = load(POSE)
    doc["candidates"], doc["failure"] = [], {"code": "NO_SUPPORT", "message": "x"}
    code, sel, _ = run(tmp_path, doc, "--selector", "rule")
    assert code == 1 and sel["error"]["code"] == "NO_POSE_CANDIDATES" and sel["error"]["kind"] == "insufficient_info"
    assert sel["render_request"]["allowed"] is False


@pytest.mark.parametrize("patch, extra", [
    (lambda d: d["candidates"][1]["requires"].__setitem__("seat_ids", [99]), ()),
    (lambda d: d["scene"].__setitem__("source", "geometry.v4"), ()),
    (lambda d: None, ("--job-id", "j_other")),
])
def test_pairing_mismatch_fails(tmp_path, patch, extra):
    doc = load(POSE)
    patch(doc)
    code, sel, dec = run(tmp_path, doc, "--selector", "rule", *extra)
    assert code == 1 and sel["error"]["code"] == "INPUT_MISMATCH" and dec["pairing"]["conflicts"]


def test_non_v5_geometry_rejected(tmp_path):
    code, sel, _ = run(tmp_path, load(POSE), "--selector", "rule", geo=ROOT / "data" / "chair2")
    assert code == 2 and sel is None


# ------------------------------------------------------------------ Jev (합성 등록 폴더)
@needs_node
@pytest.mark.parametrize("mock, fallback", [({"__raise__": "TIMEOUT"}, "TIMEOUT"),
                                            ({"answers": {}}, "MALFORMED_RESPONSE"),
                                            ({"answers": {"pose_and_position": {"choice": "Z", "confidence": 0.9}}},
                                             "UNKNOWN_CHOICE")])
def test_jev_failure_falls_back_to_rule(tmp_path, hashed, mock, fallback):
    m = tmp_path / "mock.json"
    m.write_text(json.dumps(mock), encoding="utf-8")
    code, sel, dec = run(tmp_path, load(POSE), "--selector", "jev", "--jev-mock", str(m), registry=hashed[4])
    assert code == 0 and sel["placement"]["selection"] == "rule_fallback"
    assert dec["selection"]["jev"]["fallback_reason"] == fallback
    assert sel["placement"]["pose_id"] == hashed[1]["placement"]["pose_id"]
    assert sel["placement"]["anchor_position"] == hashed[1]["placement"]["anchor_position"]
    assert render_req(tmp_path)["selection"] == "rule_fallback"


@needs_node
def test_jev_choice_and_payload_has_no_ids_or_coordinates(tmp_path, hashed):
    m = tmp_path / "mock.json"
    m.write_text(json.dumps({"answers": {"pose_and_position": {"type": "choice", "choice": "B", "confidence": 0.8,
                                                               "probabilities": {"A": 0.2, "B": 0.8}}}}),
                 encoding="utf-8")
    code, sel, dec = run(tmp_path, load(POSE), "--selector", "jev", "--jev-mock", str(m), registry=hashed[4])
    jev = dec["selection"]["jev"]
    assert code == 0 and sel["placement"]["selection"] == "jev"
    assert jev["key_to_candidate_id"]["B"].startswith(sel["pose_candidate"]["candidate_id"] + "|")
    assert render_req(tmp_path)["pose_id"] == sel["pose_candidate"]["combo_ref"] == sel["placement"]["pose_id"]
    body = json.dumps(jev["request"], ensure_ascii=False)
    assert "stand_c1" not in body and '"c1' not in body and "COL_" not in body
    for v in sel["placement"]["anchor_position"]:
        assert f"[{v}" not in body
