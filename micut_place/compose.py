"""깊이 반영 합성 미리보기.

렌더러 출력(character.png + model_manifest.json)의 배치(anchor·facing)로 같은 메시(stand_shape)를 사진 카메라에
래스터화해 캐릭터 깊이(카메라 z, m)를 만들고, 사진 깊이가 더 가까운(margin 초과) 픽셀은 캐릭터를 지운다.
tools/compose_preview.py(평면 덮어쓰기)와 달리 실제 물체 뒤 부분 가림을 반영한다.

한계: 사진 깊이 경계의 오차·반사·투명 물체는 그대로 반영된다. 캐릭터 그림자·조명은 다루지 않는다.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image

from micut_inspect import coords as C
from micut_inspect.scene import Scene

from .shape import StandShape


def rasterize_depth(scene: Scene, shape: StandShape, anchor, facing) -> np.ndarray:
    """메시를 사진 카메라로 래스터화한 캐릭터 깊이 (H,W), 빈 곳 inf. 1/z 를 화면 공간에서 보간."""
    w, h = scene.size
    cam = C.world_to_camera(shape.to_world(shape.vertices, anchor, facing), scene.R, scene.t)
    if np.any(cam[:, 2] <= 0):
        raise ValueError("카메라 뒤 정점이 있어 래스터화하지 않음")
    uv = C.camera_to_image(cam, scene.K)
    inv_z = 1.0 / cam[:, 2]
    zbuf = np.full((h, w), np.inf)
    for tri in shape.faces:
        p = uv[tri]
        u0, v0 = np.floor(p.min(0)).astype(int)
        u1, v1 = np.ceil(p.max(0)).astype(int)
        u0, v0, u1, v1 = max(u0, 0), max(v0, 0), min(u1, w), min(v1, h)
        if u0 >= u1 or v0 >= v1:
            continue
        (xa, ya), (xb, yb), (xc, yc) = p
        den = (yb - yc) * (xa - xc) + (xc - xb) * (ya - yc)
        if abs(den) < 1e-12:
            continue
        gu, gv = np.meshgrid(np.arange(u0, u1) + 0.5, np.arange(v0, v1) + 0.5)
        l1 = ((yb - yc) * (gu - xc) + (xc - xb) * (gv - yc)) / den
        l2 = ((yc - ya) * (gu - xc) + (xa - xc) * (gv - yc)) / den
        l3 = 1 - l1 - l2
        inside = (l1 >= 0) & (l2 >= 0) & (l3 >= 0)
        if not inside.any():
            continue
        z = 1.0 / (l1 * inv_z[tri[0]] + l2 * inv_z[tri[1]] + l3 * inv_z[tri[2]])
        block = zbuf[v0:v1, u0:u1]
        np.minimum(block, np.where(inside, z, np.inf), out=block)
    return zbuf


def compose(scene: Scene, shape: StandShape, render_dir: Path, out: Path, margin_m: float = 0.03,
            front_labels: tuple = ()) -> dict:
    render_dir, out = Path(render_dir), Path(out)
    man = json.loads((render_dir / "model_manifest.json").read_text(encoding="utf-8"))
    nb = man.get("normalized_local_bounds_m")
    lo, hi = shape.vertices.min(0), shape.vertices.max(0)
    if nb is None or not (np.allclose(nb["min"], lo, atol=1e-3) and np.allclose(nb["max"], hi, atol=1e-3)):
        raise ValueError("렌더 manifest 의 외형 경계가 shape 와 다름 (다른 모델·포즈)")
    a = np.array(man["anchor_position"], float)
    f = np.array(man["facing_direction_geometry"], float)
    with Image.open(render_dir / "character.png") as im:
        char = np.array(im.convert("RGBA"))
    if char.shape[1::-1] != scene.size:
        raise ValueError(f"렌더 크기 {char.shape[1::-1]} != 사진 {scene.size}")
    zbuf = rasterize_depth(scene, shape, a, f)
    alpha = char[..., 3] > 0
    photo = np.where(scene.depth_valid, scene.depth, np.inf)
    occluded = alpha & np.isfinite(zbuf) & (photo < zbuf - margin_m)
    # 강제 전경: 지정한 물체 라벨 픽셀은 깊이와 무관하게 캐릭터 앞에 둔다 ("물체 뒤에 있는 것처럼" 연출).
    # 실제 3D 겹침을 화면에서 숨기는 연출이며 물리적 배치 검증이 아니다.
    forced = np.zeros_like(alpha)
    for lab in front_labels:
        oid = scene.object_id(lab)
        if oid is None:
            raise ValueError(f"front label 없음: {lab}")
        forced |= alpha & (scene.objects_mask == oid)
    forced &= ~occluded
    occluded = occluded | forced
    # 렌더 알파는 있는데 메시 래스터가 없는 픽셀(안티앨리어싱 경계): 깊이 비교 불가
    no_mesh = alpha & ~np.isfinite(zbuf)
    out_char = char.copy()
    out_char[occluded, 3] = 0
    bg = Image.open(scene.image_path).convert("RGBA")
    out.mkdir(parents=True, exist_ok=True)
    Image.alpha_composite(bg, Image.fromarray(out_char)).save(out / "composite_depth.png")
    Image.alpha_composite(bg, Image.fromarray(char)).save(out / "composite_flat.png")
    vis = np.array(bg.convert("RGB")) // 2
    vis[alpha & ~occluded] = [60, 220, 255]
    vis[occluded] = [255, 60, 200]
    vis[forced] = [255, 150, 0]  # 강제 전경으로 숨긴 픽셀
    vis[no_mesh] = [255, 255, 0]
    Image.fromarray(vis).save(out / "occlusion_mask.png")
    labels = scene.objects_mask[occluded]
    n_alpha = int(alpha.sum())
    report = {"render_dir": str(render_dir), "anchor_position": a.tolist(), "facing_direction_geometry": f.tolist(),
              "model_id": man.get("model_id"), "shape_sha256": shape.sha256, "depth_margin_m": margin_m,
              "character_pixels": n_alpha, "occluded_pixels": int(occluded.sum()),
              "front_labels": list(front_labels), "forced_front_pixels": int(forced.sum()),
              "occluded_fraction": round(int(occluded.sum()) / max(n_alpha, 1), 4),
              "occluded_by": {scene.object_label(int(i)): int((labels == i).sum()) for i in np.unique(labels)},
              "alpha_without_mesh_depth_pixels": int(no_mesh.sum()),
              "mesh_without_alpha_pixels": int((np.isfinite(zbuf) & ~alpha).sum()),
              "note": "사진 깊이가 캐릭터보다 margin 이상 가까운 픽셀만 지움. 렌더 알파·메시 래스터 불일치 픽셀 수는 "
                      "렌더-메시 정합 확인용"}
    (out / "compose_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
