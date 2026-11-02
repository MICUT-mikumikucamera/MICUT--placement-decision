import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest

from micut_inspect.scene import load_scene
from micut_place import jev as J
from micut_place.export import compare_with_render, contract_check, render_placement
from micut_place.manifest import ManifestError, box_corners_world, load_stand_model
from micut_place.select import rank
from micut_place.stand import StandContext, StandPolicy, grid_candidates, manual_candidate

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MANIFEST = DATA / "stand_model_manifest.json"


@pytest.fixture(scope="module")
def ctx():
    return StandContext(load_scene(DATA), load_stand_model(MANIFEST), StandPolicy())


@pytest.fixture(scope="module")
def grid(ctx):
    return grid_candidates(ctx)


# ---------------------------------------------------------------- manifest
def test_manifest_bounds_not_rescaled_and_asymmetric():
    m = load_stand_model(MANIFEST)
    raw = json.loads(MANIFEST.read_text())
    assert m.local_max[1] == pytest.approx(1.58)  # 1.58 * applied_uniform_scale 이 아님
    assert raw["applied_uniform_scale"] != 1.0
    assert m.local_min[2] == pytest.approx(-0.41771, abs=1e-5)  # 뒤 0.42
    assert m.local_max[2] == pytest.approx(0.10174, abs=1e-5)   # 앞 0.10
    assert m.front_check == "verified_against_manifest_snapshot"


@pytest.mark.parametrize("patch, msg", [
    (lambda d: d["normalized_local_bounds_m"]["size"].__setitem__(0, 0.7), "size != max-min"),
    (lambda d: d.__setitem__("target_height_m", 1.5), "target_height_m"),
    (lambda d: d.__setitem__("unit", "cm"), "unit"),
])
def test_manifest_rejects_inconsistent(tmp_path, patch, msg):
    d = json.loads(MANIFEST.read_text())
    patch(d)
    p = tmp_path / "m.json"
    p.write_text(json.dumps(d))
    with pytest.raises(ManifestError, match=msg):
        load_stand_model(p)


# ---------------------------------------------------------------- 렌더 대조
def test_box_projection_contains_teammate_render_bbox(ctx):
    """렌더 측 보고서(정점 bbox)를 외형 상자 투영이 포함해야 보수적 근사다."""
    rep = json.loads((ROOT / "docs/validation/geometry_example_report.json").read_text())
    a = np.array([0.3, 0.0, 0.8])  # 렌더 측 연결 테스트 위치 (유효 배치 아님)
    framing = ctx._framing(a, ctx.facing_look_at_camera(a))
    assert framing["status"] != "guaranteed_in_frame"
    cand = {"anchor_world_m": a.tolist(), "checks": {"framing_box": framing}}
    cmp = compare_with_render(cand, {"fully_in_frame": rep["projection"]["fully_in_frame"],
                                     "bbox_px": rep["projection"]["bbox_px"]})
    assert cmp["box_contains_render_bbox"] and cmp["consistent"]


# ---------------------------------------------------------------- 수동 선택
def test_manual_floor_pick_reproducible(ctx):
    a = manual_candidate(ctx, 150, 900)
    b = manual_candidate(ctx, 150, 900)
    assert a["anchor_world_m"] == b["anchor_world_m"] and a["anchor_world_m"][1] == 0.0
    assert a["checks"]["floor_region"]["status"] == "pass"
    assert a["checks"]["ground_height"]["status"] == "pass"
    assert a["anchor_ref"] == {"kind": "manual_pixel", "pixel_index": [150, 900], "pixel_center_rule": "+0.5"}


def test_manual_table_and_outside(ctx):
    t = manual_candidate(ctx, 384, 900)  # 금색 받침 (table 라벨)
    assert {"UNSUPPORTED_OBJECT", "OUTSIDE_CANDIDATE"} <= set(t["reasons"])
    assert manual_candidate(ctx, 768, 0)["reasons"] == ["OUTSIDE_IMAGE"]


def test_candidate_id_3_is_not_floor_object_3(ctx):
    sc = ctx.scene
    vs, us = np.nonzero(sc.cand_mask == 3)  # 왼쪽 좌판 후보. floor 물체 ID 도 3
    c = manual_candidate(ctx, int(us[len(us) // 2]), int(vs[len(vs) // 2]))
    assert "OUTSIDE_CANDIDATE" in c["reasons"]
    assert c["checks"]["floor_region"]["candidate_id"] == 3


def test_floor_labelled_base_rim_rejected(ctx):
    """바닥 후보·floor 라벨이지만 table(받침) 픽셀 바로 옆인 점은 받침 여유 검사로 제외된다."""
    sc = ctx.scene
    table = sc.objects_mask == sc.object_id("table")
    near = np.zeros_like(table)
    for dv in range(-8, 9):  # sample1 은 floor 와 table 사이에 미분류 띠가 있어 3px 이내 접촉 없음
        for du in range(-8, 9):
            near |= np.roll(np.roll(table, dv, 0), du, 1)
    rim = ctx.allowed_floor & near
    rim[:820] = False  # 받침 영역(이미지 하단)만
    vs, us = np.nonzero(rim)
    assert len(us) > 0
    c = manual_candidate(ctx, int(us[0]), int(vs[0]))
    assert c["checks"]["floor_region"]["status"] == "pass"
    assert "NEAR_SUSPICIOUS_GROUND" in c["reasons"]


# ---------------------------------------------------------------- 자동 후보
def test_grid_deterministic_and_sample1_has_no_valid(ctx, grid):
    again = grid_candidates(ctx)
    assert [(c["id"], c["anchor_world_m"], c["reasons"]) for c in grid] == \
           [(c["id"], c["anchor_world_m"], c["reasons"]) for c in again]
    assert len({c["id"] for c in grid}) == len(grid)
    assert not [c for c in grid if c["status"] == "eligible"]
    # 필수 조건 실패 후보는 순위·선택에 들어갈 수 없다
    with pytest.raises(ValueError):
        rank(grid[:3], 768)
    res = J.choose([], "s", J.JevConfig(), transport=lambda *a: pytest.fail("빈 후보로 호출"), transport_kind="mock")
    assert res["status"] == "no_valid_candidate" and res["jev"]["called"] is False


def test_unverifiable_items_stay_unknown(grid):
    c = next(c for c in grid if "framing_box" in c["checks"])
    assert c["checks"]["unobserved_collision"]["status"] == "unknown"
    assert c["checks"]["body_collision"]["status"] == "not_checked"
    assert c["checks"]["render_framing"]["status"] == "not_checked"


# ---------------------------------------------------------------- 렌더 계약
def test_render_placement_contract(tmp_path):
    p = render_placement({"anchor_world_m": [-0.2, 0.0, 0.7]})
    assert p == {"coordinate_frame": "geometry_world", "unit": "m", "anchor_type": "feet_center_on_ground",
                 "anchor_position": [-0.2, 0.0, 0.7], "action": "stand", "pose_id": "stand_default",
                 "facing_rule": "look_at_camera"}
    assert contract_check(p, DATA / "spatial_info.json")["status"] == "pass"
    bad = json.loads((DATA / "spatial_info.json").read_text(encoding="utf-8"))
    del bad["camera"]["fx"]
    (tmp_path / "s.json").write_text(json.dumps(bad))
    assert contract_check(p, tmp_path / "s.json")["status"] == "fail"
    with pytest.raises(ValueError):
        render_placement({"anchor_world_m": [0, 0.45, 1.4]})  # 좌석 높이는 서기 계약 밖


# ---------------------------------------------------------------- Jev
def fake(cid, overflow, gap, u):
    return {"id": cid, "status": "eligible", "reasons": [], "anchor_world_m": [0.123, 0.0, 0.987],
            "anchor_image_coord": [u, 800.0],
            "checks": {"framing_box": {"status": "possibly_cropped", "overflow_px": overflow,
                                       "margins_px": {"left": 10, "right": 20, "top": -overflow, "bottom": 30}},
                       "observed_obstacles": {"nearest_obstacle_gap_m": gap},
                       "support": {"nearest_suspicious_gap_m": 0.3},
                       "screen": {"anchor_u_bin": "center", "box_overlap_2d": {"table": 0.2}}}}


FAKES = [fake("stand_c1_x+010_z+080", 30, 0.2, 400), fake("stand_c1_x-010_z+080", 10, 0.2, 380),
         fake("stand_c1_x+000_z+090", 10, 0.4, 390)]


def ranked():
    return rank(FAKES, 768)


def answer(choice, conf=0.8, probs=None):
    return {"model": "jev-test", "answers": {J.QUESTION_ID: {
        "type": "choice", "choice": choice, "confidence": conf,
        "probabilities": probs if probs is not None else {"A": 0.1, "B": 0.8, "C": 0.1}}}}


def test_rule_rank_order():
    assert [c["id"] for c in ranked()] == ["stand_c1_x+000_z+090", "stand_c1_x-010_z+080", "stand_c1_x+010_z+080"]


def test_jev_valid_choice_maps_to_candidate():
    sent = {}

    def t(payload, cfg):
        sent.update(payload)
        return answer("B")
    res = J.choose(ranked(), "state", J.JevConfig(), t, "mock")
    assert res["source"] == "jev" and res["candidate"]["id"] == "stand_c1_x-010_z+080"
    assert res["jev"]["transport"] == "mock" and res["jev"]["answer"]["model"] == "jev-test"
    body = json.dumps(sent)
    assert "stand_c1" not in body and "0.123" not in body and "0.987" not in body  # ID·좌표 미전송
    assert list(sent["questions"][J.QUESTION_ID]["criteria"]) == ["A", "B", "C"]


@pytest.mark.parametrize("transport, code", [
    (lambda p, c: answer("Z", probs={"A": 1.0}), "UNKNOWN_CHOICE"),
    (lambda p, c: {"model": "x"}, "MALFORMED_RESPONSE"),
    (lambda p, c: answer("A", probs={"A": 0.9, "B": 0.9}), "MALFORMED_RESPONSE"),
    (lambda p, c: answer("A", conf=1.7), "MALFORMED_RESPONSE"),
    (lambda p, c: (_ for _ in ()).throw(J.JevError("TIMEOUT")), "TIMEOUT"),
    (lambda p, c: (_ for _ in ()).throw(ConnectionResetError("x")), "TRANSPORT_ERROR"),
])
def test_jev_invalid_falls_back_to_rule(transport, code):
    res = J.choose(ranked(), "state", J.JevConfig(), transport, "mock")
    assert res["source"] == "rule_fallback" and res["reason_codes"] == [code]
    assert res["candidate"]["id"] == ranked()[0]["id"]  # 같은 후보 집합의 규칙 1순위


def test_jev_low_confidence_only_when_threshold_set():
    t = lambda p, c: answer("C", conf=0.3)
    assert J.choose(ranked(), "s", J.JevConfig(), t, "mock")["source"] == "jev"
    res = J.choose(ranked(), "s", J.JevConfig(min_confidence=0.5), t, "mock")
    assert res["source"] == "rule_fallback" and res["reason_codes"] == ["LOW_CONFIDENCE"]


def test_jev_skips_and_no_key():
    one = J.choose(ranked()[:1], "s", J.JevConfig(), lambda *a: pytest.fail("호출 안 됨"), "mock")
    assert one["source"] == "rule" and one["jev"]["skip_reason"] == "SINGLE_CANDIDATE"
    nokey = J.choose(ranked(), "s", J.JevConfig(), None, "none")
    assert nokey["source"] == "rule_fallback" and nokey["reason_codes"] == ["NO_API_KEY"]
    trunc = J.choose(ranked(), "s", J.JevConfig(max_options=2), lambda p, c: answer("B", probs={"A": .5, "B": .5}),
                     "mock")
    assert trunc["jev"]["options_sent"] == 2 and trunc["jev"]["options_truncated"] == 1


def test_http_transport_against_local_server():
    """실제 HTTP 코드 경로(헤더·직렬화·오류 매핑)를 로컬 서버로 검증. TypeSafe API 호출 아님."""
    seen = {}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["auth"] = self.headers["Authorization"]
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            code = 500 if seen["body"]["model"] == "fail" else 200
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(answer("A", probs={"A": 1.0})).encode())

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = J.JevConfig(endpoint=f"http://127.0.0.1:{srv.server_address[1]}/v1/systemone", timeout_s=5)
        send = J.http_transport("test-key")
        assert J.parse_choice(send({"model": "jev-latest"}, cfg), ["A"])["choice"] == "A"
        assert seen["auth"] == "Bearer test-key"
        with pytest.raises(J.JevError) as e:
            send({"model": "fail"}, cfg)
        assert e.value.code == "HTTP_500"
    finally:
        srv.shutdown()
