"""착석(sit_default) 후보 테스트. 입력: data/chair2 (헬스장 플랫 벤치, 깊이는 좌판 0.44m 가정으로 보정됨).
사진은 chair2 한 장뿐이다."""
import json
from pathlib import Path

import numpy as np
import pytest

from micut_inspect.scene import load_scene
from micut_place import jev as J
from micut_place import sit as S
from micut_place.export import render_placement
from micut_place.manifest import ManifestError, load_stand_model
from micut_place.shape import load_pose_shape
from micut_place.stand import StandContext, StandPolicy

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "chair2"
MAN = json.loads((DATA / "sit_shape_manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ctx():
    shape = load_pose_shape(DATA / "sit_shape.npz", MAN)
    return StandContext(load_scene(DATA), load_stand_model(ROOT / "data/stand_model_manifest.json"), StandPolicy(),
                        shape)


@pytest.fixture(scope="module")
def sctx(ctx):
    from micut_ik.contracts import pose_registry
    return S.SitContext(ctx, S.SitPolicy.from_file(None, pose_registry()["sit_default"]),
                        S.PoseShapeInfo.from_manifest(MAN))


@pytest.fixture(scope="module")
def cands(sctx):
    return S.sit_candidates(sctx)


def test_pose_shape_matches_render_manifest(tmp_path):
    with np.load(DATA / "sit_shape.npz") as d:
        arrays = dict(d)
    sh = load_pose_shape(DATA / "sit_shape.npz", MAN)
    assert sh.band_y0 < -0.4 and sh.vertices[:, 1].min() < -0.4  # 발이 기준점(골반) 아래
    arrays["local_vertices"] = arrays["local_vertices"] * 1.05
    np.savez(tmp_path / "s.npz", **arrays)
    with pytest.raises(ManifestError, match="SHAPE_MANIFEST_MISMATCH"):
        load_pose_shape(tmp_path / "s.npz", MAN)


def test_seat_geometry(ctx):
    seat = S.seat_geometry(ctx, 5)
    assert seat.on_object == "bench" and abs(seat.height_m - 0.44) < 0.01
    assert seat.long_range[1] - seat.long_range[0] > 0.8           # 벤치 길이 방향
    assert 0.2 < seat.short_range[1] - seat.short_range[0] < 0.35  # 좌판 폭
    assert abs(seat.long_axis @ seat.short_axis) < 1e-9


def test_candidates_deterministic_and_rules(sctx, cands):
    again = S.sit_candidates(sctx)
    assert [(c["id"], c["reasons"]) for c in cands[0]] == [(c["id"], c["reasons"]) for c in again[0]]
    by = {c["id"]: c for c in cands[0]}
    # 벤치 뒤쪽을 바라보면 발 위치가 벤치에 가려 관측 바닥이 없다
    assert all("FEET_NOT_ON_OBSERVED_FLOOR" in c["reasons"] for c in cands[0] if c["anchor_ref"]["facing_side"] == "p")
    eligible = [c for c in cands[0] if c["status"] == "eligible"]
    assert {c["id"] for c in eligible} == {"sit_s5_n_+000", "sit_s5_n_-020"}
    c = by["sit_s5_n_+000"]
    assert c["checks"]["framing_mesh"]["status"] == "in_frame"
    assert c["checks"]["body_collision"]["status"] == "pass_observed_points"
    assert c["facing_camera_dot"] > 0.8
    assert S.rank(eligible, 768)[0]["id"] == "sit_s5_n_+000"


def test_support_zone_is_seat_only(sctx, ctx):
    seat = S.seat_geometry(ctx, 5)
    zone = sctx._support_zone(seat)
    y = ctx.obstacle_pts[zone, 1]
    assert zone.any() and y.min() > seat.height_m - 0.101 and y.max() < seat.top_m + 0.041
    assert not (zone & (ctx.obstacle_pts[:, 1] > 1.0)).any()  # 랙·벽 위쪽은 지지면이 아님


def test_render_placement_passes_ik_contract(cands):
    from micut_ik.contracts import Placement
    c = next(c for c in cands[0] if c["id"] == "sit_s5_n_+000")
    p = render_placement(c)
    parsed = Placement.parse(p)
    assert parsed.pose_id == "sit_default" and parsed.support_candidate_id == 5
    assert abs(parsed.anchor_position[1] - c["anchor_world_m"][1]) < 1e-9


def test_sit_jev_payload_has_no_coordinates_or_ids(cands):
    ranked = S.rank([c for c in cands[0] if c["status"] == "eligible"], 768)
    sent = {}

    def t(payload, cfg):
        sent.update(payload)
        return {"model": "m", "answers": {"sit_position": {"type": "choice", "choice": "B", "confidence": 0.9,
                                                           "probabilities": {"A": 0.1, "B": 0.9}}}}
    res = J.choose(ranked, "state", J.JevConfig(), t, "mock", S.summarize, S.SIT_INSTRUCTIONS, "sit_position",
                   S.SIT_RANK_VERSION)
    assert res["source"] == "jev" and res["candidate"]["id"] == ranked[1]["id"]
    body = json.dumps(sent)
    assert "sit_s5" not in body and "seated position" in body
    for c in ranked:
        for v in c["anchor_world_m"]:
            assert f"{v}" not in body
    bad = J.choose(ranked, "state", J.JevConfig(), lambda p, c: {"answers": {}}, "mock", S.summarize,
                   S.SIT_INSTRUCTIONS, "sit_position", S.SIT_RANK_VERSION)
    assert bad["source"] == "rule_fallback" and bad["candidate"]["id"] == ranked[0]["id"]
