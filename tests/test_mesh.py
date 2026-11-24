"""실제 메시(stand_shape.npz) 기반 검사, 깊이 합성, Jev 키·연결 확인 테스트. 사진은 sample1 한 장뿐이다."""
import json
from pathlib import Path

import numpy as np
import pytest

from micut_inspect.scene import load_scene
from micut_place import jev as J
from micut_place.compose import rasterize_depth
from micut_place.manifest import ManifestError, load_stand_model
from micut_place.shape import convex_hull, hull_distance, load_stand_shape
from micut_place.stand import StandContext, StandPolicy, grid_candidates, manual_candidate

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MANIFEST = DATA / "stand_model_manifest.json"
SHAPE = DATA / "stand_shape.npz"


@pytest.fixture(scope="module")
def model():
    return load_stand_model(MANIFEST)


@pytest.fixture(scope="module")
def shape(model):
    return load_stand_shape(SHAPE, model)


@pytest.fixture(scope="module")
def mctx(model, shape):
    return StandContext(load_scene(DATA), model, StandPolicy(), shape)


@pytest.fixture(scope="module")
def mgrid(mctx):
    return grid_candidates(mctx)


# ---------------------------------------------------------------- shape
def test_shape_matches_manifest_and_world_roundtrip(shape, model):
    np.testing.assert_allclose(shape.vertices.min(0), model.local_min, atol=1e-4)
    np.testing.assert_allclose(shape.vertices.max(0), model.local_max, atol=1e-4)
    with np.load(SHAPE) as d:  # Blender 가 배치한 월드 정점을 우리 변환으로 재현
        w = shape.to_world(shape.vertices, d["anchor"], d["facing"])
        np.testing.assert_allclose(w, d["world_vertices"], atol=1e-9)
    assert len(shape.sole_xz) > 10 and np.abs(shape.sole_xz).max() < 0.15


def test_shape_rejects_other_scale(tmp_path, model):
    with np.load(SHAPE) as d:
        arrays = dict(d)
    arrays["local_vertices"] = arrays["local_vertices"] * 1.05  # 배율 재적용 = 다른 모델
    np.savez(tmp_path / "s.npz", **arrays)
    with pytest.raises(ManifestError, match="SHAPE_MANIFEST_MISMATCH"):
        load_stand_shape(tmp_path / "s.npz", model)


def test_hull_distance():
    sq = convex_hull(np.array([[0, 0], [1, 0], [1, 1], [0, 1], [0.5, 0.5]], float))
    assert len(sq) == 4
    d = hull_distance(sq, np.array([[0.5, 0.5], [2.0, 0.5], [-1.0, -1.0]]))
    np.testing.assert_allclose(d, [0, 1, np.sqrt(2)], atol=1e-3)


# ---------------------------------------------------------------- 화면 판정 = 렌더 기준
def test_mesh_framing_equals_teammate_render_bbox(mctx):
    rep = json.loads((ROOT / "docs/validation/geometry_example_report.json").read_text())
    a = np.array([0.3, 0.0, 0.8])  # 렌더 측 연결 테스트 위치 (유효 배치 아님)
    fm = mctx._framing_mesh(a, mctx.facing_look_at_camera(a))
    np.testing.assert_allclose(fm["bbox_px"]["min"], rep["projection"]["bbox_px"]["min"], atol=0.02)
    np.testing.assert_allclose(fm["bbox_px"]["max"], rep["projection"]["bbox_px"]["max"], atol=0.02)
    assert (fm["status"] == "in_frame") == rep["projection"]["fully_in_frame"]


# ---------------------------------------------------------------- sample1 결과
def test_mesh_grid_sample1_no_valid_and_in_frame_zone_hits_table(mgrid):
    assert not [c for c in mgrid if c["status"] == "eligible"]
    in_frame = [c for c in mgrid if c["checks"].get("framing_mesh", {}).get("status") == "in_frame"]
    assert in_frame, "전신이 화면에 들어오는 위치 자체는 있어야 함"
    # 전신이 들어오는 위치는 모두 테이블 관측 점과 메시가 겹친다 (상자 과보수 탓이 아님)
    assert all("table" in c["checks"]["observed_obstacles"]["labels_in_envelope"] for c in in_frame)


def test_hidden_space_accepted_but_visible_collision_rejected(mgrid):
    """가려진 공간 충돌은 허용(합성에서 가려짐), 관측된 테이블과의 충돌은 여전히 제외."""
    acc = [c for c in mgrid if c["checks"].get("unobserved_collision", {}).get("status") == "accepted_occluded"]
    assert acc
    for c in acc:
        u = c["checks"]["unobserved_collision"]
        assert u["hidden_vertex_fraction"] > 0 and u["unknown_vertex_fraction"] == 0
        assert c["checks"]["framing_mesh"]["status"] == "in_frame"
        assert "OBSTACLE_IN_ENVELOPE" in c["reasons"]


def test_mesh_mode_records_measured_status(mgrid):
    c = next(c for c in mgrid if "visibility" in c["checks"])
    fr = c["checks"]["visibility"]["fractions"]
    assert abs(sum(fr.values()) - 1) < 1e-3
    assert c["checks"]["unobserved_collision"]["status"] in ("pass", "unknown", "accepted_occluded")
    assert c["checks"]["body_collision"]["status"] in ("fail", "pass_observed_points")
    assert c["checks"]["render_framing"]["status"] == "not_checked"
    assert c["check_mode"] == "mesh"


def test_behind_table_spot_is_hidden_by_table_and_rejected(mctx):
    c = manual_candidate(mctx, 560, 690)
    vis = c["checks"]["visibility"]
    assert vis["fractions"]["hidden"] > 0.01 and max(vis["hidden_by"], key=vis["hidden_by"].get) == "table"
    assert c["checks"]["unobserved_collision"]["status"] == "unknown"  # 화면 밖 정점이 있어 가림 보장 없음
    assert "OBSTACLE_IN_ENVELOPE" in c["reasons"]  # 가림(허용)과 충돌(제외)을 구분해 기록


def test_rasterized_depth_matches_vertex_depth(mctx, shape):
    a = np.array([-0.544, 0.0, 0.4827])
    f = mctx.facing_look_at_camera(a)
    zbuf = rasterize_depth(mctx.scene, shape, a, f)
    from micut_inspect import coords as C
    cam = C.world_to_camera(shape.to_world(shape.vertices, a, f), mctx.scene.R, mctx.scene.t)
    uv = C.camera_to_image(cam, mctx.scene.K)
    w, h = mctx.scene.size
    ok = (uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < h)
    d = zbuf[uv[ok, 1].astype(int), uv[ok, 0].astype(int)] - cam[ok, 2]
    # 래스터 깊이는 그 픽셀의 가장 앞면 → 정점 깊이보다 크지 않다 (픽셀 내 보간 오차 여유).
    # 예외는 픽셀 중심이 삼각형 밖인 실루엣 가장자리 정점(치마 끝·손, 약 4%)뿐이어야 한다.
    assert (d <= 0.02).mean() > 0.95


# ---------------------------------------------------------------- Jev 키·연결 확인
def test_api_key_priority(tmp_path, monkeypatch):
    kf = tmp_path / "key"
    kf.write_text("file-key\n")
    monkeypatch.setattr(J, "DEFAULT_KEY_FILE", tmp_path / "missing")
    monkeypatch.setattr(J, "DOTENV_FILE", tmp_path / "missing.env")
    monkeypatch.setenv(J.API_KEY_ENV, "env-key")
    assert J.load_api_key(kf) == ("env-key", f"env:{J.API_KEY_ENV}")
    monkeypatch.delenv(J.API_KEY_ENV)
    assert J.load_api_key(kf) == ("file-key", "file")
    assert J.load_api_key() == (None, "none")
    with pytest.raises(J.JevError, match="NO_API_KEY"):
        J.load_api_key(tmp_path / "nope")
    monkeypatch.setattr(J, "DEFAULT_KEY_FILE", kf)
    assert J.load_api_key() == ("file-key", "default_key_file")
    env = tmp_path / ".env"
    env.write_text("# c\nOTHER=1\nexport TYPESAFE_API_KEY='dot-key'\nNOT A PAIR\n")
    monkeypatch.setattr(J, "DOTENV_FILE", env)
    assert J.load_api_key() == ("dot-key", ".env")       # .env 가 기본 키 파일보다 우선
    assert J.load_api_key(kf) == ("file-key", "file")    # 명시한 키 파일이 .env 보다 우선


def test_ping_mock_valid_and_invalid():
    ok = J.ping(J.JevConfig(), lambda p, c: {"model": "m", "answers": {J.PING_QUESTION: {
        "type": "choice", "choice": "B", "confidence": 0.9, "probabilities": {"A": 0.1, "B": 0.9}}}})
    assert ok["ok"] and ok["matches_expected"]
    assert "table" not in json.dumps(ok["request"])  # 장면 데이터 미전송
    bad = J.ping(J.JevConfig(), lambda p, c: {"answers": {J.PING_QUESTION: {"choice": "C", "confidence": 1}}})
    assert not bad["ok"] and bad["error"] == "UNKNOWN_CHOICE"


def test_mesh_summary_has_no_coordinates_or_ids(mctx):
    c = manual_candidate(mctx, 560, 690)
    text = J.summarize(c)
    assert "exact character mesh" in text and "hidden behind" in text
    for v in c["anchor_world_m"]:
        if v:
            assert f"{v}" not in text
    assert c["id"] not in text


def test_mesh_crop_uses_common_framing_policy(mctx, tmp_path):
    """메시 모드 잘림: 전체 정점 비율 95% 미만이면 OUT_OF_FRAME, 이상이면 부위 확인 불가로 unknown (선택 제외).
    이전 allow_crop 정책 키는 공통 정책으로 대체되어 거부한다."""
    a = np.array([-0.8, 0.0, 0.9])
    c = mctx.evaluate("t", {}, a)
    fm, fp = c["checks"]["framing_mesh"], c["checks"]["framing_policy"]
    assert fm["status"] == "cropped" and 0 < fm["visible_vertex_fraction"] < 1
    assert fp["stage"] == "predicted_reference_mesh" and fp["overall"]["unit"].startswith("vertex count")
    if fm["visible_vertex_fraction"] < 0.95:
        assert c["reasons"] == ["OUT_OF_FRAME"] and fp["verdict"] == "fail"
    else:
        assert c["status"] == "unknown" and "FRAMING_UNKNOWN" in c["unknown"]
    p = tmp_path / "pol.json"
    p.write_text('{"allow_crop": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="공통 화면 판정"):
        StandPolicy.from_file(p)
