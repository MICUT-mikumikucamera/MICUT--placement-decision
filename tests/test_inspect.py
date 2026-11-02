import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from micut_inspect import coords as C
from micut_inspect.query import candidate_summary, query_pixel
from micut_inspect.scene import InputError, load_scene

SAMPLE = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(scope="module")
def scene():
    return load_scene(SAMPLE)


def test_roundtrip_pixel_world_pixel(scene):
    rng = np.random.default_rng(0)
    w, h = scene.size
    for u, v in zip(rng.integers(0, w, 500), rng.integers(0, h, 500)):
        q = query_pixel(scene, int(u), int(v))
        assert q["roundtrip"]["ok"], q
        assert q["image_coord_center"] == [u + 0.5, v + 0.5]


def test_no_double_half_pixel():
    K = C.Intrinsics(100.0, 100.0, 50.0, 50.0)
    # 주점 픽셀 중심 (cx, cy) 의 x, y 는 0 이어야 한다. 인덱스 49 → 중심 49.5 ≠ cx
    p = C.image_to_camera(*C.index_to_image(50, 50), 2.0, K)
    assert p[0] == pytest.approx(0.01) and p[1] == pytest.approx(0.01)
    assert C.camera_to_image([0, 0, 2.0], K).tolist() == [50.0, 50.0]
    assert np.isnan(C.camera_to_image([0, 0, -1.0], K)).all()


def test_candidate_and_object_ids_are_separate(scene):
    # 후보 3(왼쪽 좌판) 픽셀은 물체 ID 3(floor)이 아니다
    vs, us = np.nonzero(scene.cand_mask == 3)
    q = query_pixel(scene, int(us[len(us) // 2]), int(vs[len(vs) // 2]))
    assert q["candidate"] == {"id": 3, "label": "seat on sofa"}
    assert q["object"]["label"] != "floor"
    assert scene.object_id("floor") == 3


def test_sample1_stats(scene):
    assert scene.size == (768, 1024)
    assert scene.depth.dtype == np.float32
    assert np.unique(scene.objects_mask).tolist() == [0, 1, 2, 3, 4]
    rows = {r["id"]: r for r in candidate_summary(scene)}
    assert rows[1]["object_overlap_px"]["table"] == 5889
    assert rows[1]["object_overlap_px"]["unclassified"] == 7781
    for cid in (2, 3, 4):
        assert rows[cid]["center_world_projected"]["inside_candidate_mask"]
    codes = {i.code for i in scene.issues}
    assert {"IMAGE_FILENAME_MISMATCH", "OBJECT_AREA_MISMATCH", "R_HAS_REFLECTION"} <= codes


def test_outside_image_not_clamped(scene):
    w, h = scene.size
    for u, v in [(-1, 0), (w, 0), (0, h)]:
        assert query_pixel(scene, u, v)["status"] == "OUTSIDE_IMAGE"


def _copy_sample(tmp_path):
    d = tmp_path / "s"
    shutil.copytree(SAMPLE, d)
    return d


def test_invalid_depth_pixel_reported(tmp_path):
    d = _copy_sample(tmp_path)
    depth = np.load(d / "depth.npy")
    depth[10, 20] = np.nan
    np.save(d / "depth.npy", depth)
    s = load_scene(d)
    assert "INVALID_DEPTH_PIXELS" in {i.code for i in s.issues}
    assert query_pixel(s, 20, 10)["status"] == "INVALID_DEPTH_PIXEL"


def test_size_mismatch_rejected(tmp_path):
    d = _copy_sample(tmp_path)
    np.save(d / "depth.npy", np.ones((100, 100), np.float32))
    with pytest.raises(InputError, match="해상도 불일치"):
        load_scene(d)


def test_relative_depth_rejected(tmp_path):
    d = _copy_sample(tmp_path)
    info = json.loads((d / "spatial_info.json").read_text(encoding="utf-8"))
    info["depth"]["kind"] = "relative"
    (d / "spatial_info.json").write_text(json.dumps(info), encoding="utf-8")
    with pytest.raises(InputError) as e:
        load_scene(d)
    assert e.value.code == "UNSUPPORTED_DEPTH"


def test_missing_transform_rejected(tmp_path):
    d = _copy_sample(tmp_path)
    info = json.loads((d / "spatial_info.json").read_text(encoding="utf-8"))
    del info["ground_plane"]["cam_to_world"]
    (d / "spatial_info.json").write_text(json.dumps(info), encoding="utf-8")
    with pytest.raises(InputError, match="cam_to_world"):
        load_scene(d)


def test_viewer_click_maps_to_original_pixel(scene, tmp_path):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.backend_bases import MouseEvent

    from micut_inspect.viewer import Viewer

    v = Viewer(scene, tmp_path / "picks.json")
    v.fig.canvas.draw()
    # 데이터 좌표 (695.5, 461.5) 위치를 화면 좌표로 변환해 클릭
    x, y = v.ax.transData.transform((695.5, 461.5))
    v.on_click(MouseEvent("button_press_event", v.fig.canvas, x, y, button=1))
    assert v.picks[-1]["pixel_index"] == [695, 461]
    assert v.picks[-1]["candidate"]["id"] == 2
