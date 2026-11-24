"""Blender 에서 내보낸 실제 서기 메시(tools/export_stand_shape.py)를 배치 검사에 쓰는 형태로 준비한다.

로컬 좌표 = manifest normalized_local_bounds_m 과 같은 축: +Y 위, +Z 캐릭터 앞, 발 기준점이 원점.
월드 변환은 horizontal_frame(facing) 의 (r, f) 로: p_world = a + x*r + y*up + z*f (det +1 회전).
배율은 다시 곱하지 않는다 (export 시점에 이미 정규화된 m 단위).

- 화면 판정: 렌더러 projection_report 와 같은 정점 집합 → 정점 bbox 가 렌더 보고서와 같은 기준
- 충돌: 높이 띠별 수평 볼록 껍질(삼각형 조밀화 표본 기반). 다리·팔 사이 빈 공간을 채우므로 보수적
- 발바닥: 발 vertex group 가중치 ≥ threshold 이고 바닥에서 1.2cm 이내인 정점 (렌더러 sole_anchor 와 같은 규칙)
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .manifest import ManifestError, StandModel, horizontal_frame

SOLE_BAND_M = 0.012  # micut_ik.blender_adapter.sole_anchor 와 같은 값


@dataclass
class StandShape:
    path: str
    sha256: str
    vertices: np.ndarray          # (N,3) 로컬 m. 렌더러가 bbox 를 계산하는 정점과 같다
    faces: np.ndarray             # (M,3) 삼각형 정점 인덱스
    samples: np.ndarray           # (K,3) 삼각형 조밀화 표면 표본
    sole_xz: np.ndarray           # (S,2) 발바닥 표본 (2cm 격자로 중복 제거)
    band_h: float
    hulls: list = field(default_factory=list)  # 띠 k: y∈[y0+k*h, y0+(k+1)*h] 의 볼록 껍질 (m,2) CCW, 없으면 None
    sample_spacing_m: float = 0.02
    notes: list = field(default_factory=list)
    band_y0: float = 0.0          # 첫 띠의 아래 경계 (서기 0, 앉기는 발 높이 = 음수)

    def to_world(self, local, anchor, facing) -> np.ndarray:
        f, r = horizontal_frame(facing)
        local = np.asarray(local, float)
        return (np.asarray(anchor, float) + local[..., :1] * r + local[..., 1:2] * np.array([0., 1., 0.])
                + local[..., 2:3] * f)

    def band_index(self, y) -> np.ndarray:
        return np.clip(np.floor((np.asarray(y) - self.band_y0) / self.band_h).astype(int), 0, len(self.hulls) - 1)


def convex_hull(pts: np.ndarray) -> np.ndarray | None:
    """Andrew monotone chain, CCW, 중복 끝점 없음. 2mm 격자로 양자화 후 계산 (경계 오차 ≤1.5mm)."""
    pts = np.unique(np.round(pts / 0.002), axis=0) * 0.002
    if len(pts) < 3:
        return pts if len(pts) else None
    pts = [tuple(p) for p in pts[np.lexsort((pts[:, 1], pts[:, 0]))].tolist()]

    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]
    return np.array(half(pts) + half(pts[::-1]))


def hull_distance(poly: np.ndarray, q: np.ndarray) -> np.ndarray:
    """볼록 다각형(CCW)까지 거리. 내부 0."""
    if poly is None or len(poly) == 0:
        return np.full(len(q), np.inf)
    if len(poly) < 3:
        return np.min(np.linalg.norm(q[:, None] - poly[None], axis=2), 1)
    a, b = poly, np.roll(poly, -1, 0)
    e = b - a                                            # (m,2)
    w = q[:, None, :] - a[None]                          # (n,m,2)
    cross = e[None, :, 0] * w[..., 1] - e[None, :, 1] * w[..., 0]
    inside = (cross >= 0).all(1)
    t = np.clip((w * e[None]).sum(2) / (e * e).sum(1)[None], 0, 1)
    d = np.linalg.norm(w - t[..., None] * e[None], axis=2).min(1)
    return np.where(inside, 0.0, d)


def _densify(v: np.ndarray, faces: np.ndarray, spacing: float) -> np.ndarray:
    tri = v[faces]                                       # (M,3,3)
    edge = np.max(np.linalg.norm(tri - np.roll(tri, 1, 1), axis=2), 1)
    n_sub = np.maximum(np.ceil(edge / spacing).astype(int), 1)
    out = [v]
    for n in np.unique(n_sub):
        if n <= 1:
            continue
        ij = np.array([(i, j) for i in range(n + 1) for j in range(n + 1 - i)], float) / n
        bary = np.column_stack([1 - ij.sum(1), ij])      # (P,3)
        t = tri[n_sub == n]
        out.append(np.einsum("pk,mkd->mpd", bary, t).reshape(-1, 3))
    return np.concatenate(out)


def _read_npz(path: Path):
    with np.load(path) as d:
        v, faces, fw = d["local_vertices"].astype(float), d["faces"], d["foot_weight"]
    if len(fw) != len(v) or faces.max() >= len(v):
        raise ManifestError("SHAPE_INVALID: 정점·면·가중치 개수 불일치")
    return v, faces, fw


def _build(path: Path, v, faces, fw, band_h, spacing, foot_weight_threshold) -> StandShape:
    samples = _densify(v, faces, spacing)
    feet = v[fw >= foot_weight_threshold]
    if len(feet) == 0:
        raise ManifestError("SHAPE_NO_SOLE: 발 vertex group 가중치 정점 없음")
    # 렌더러 sole_anchor 와 같은 규칙: 발 정점 중 가장 낮은 높이에서 1.2cm 이내
    sole = feet[feet[:, 1] <= feet[:, 1].min() + SOLE_BAND_M]
    sole_xz = np.unique(np.round(sole[:, [0, 2]] / 0.02) * 0.02, axis=0)
    y0 = float(np.floor(v[:, 1].min() / band_h) * band_h)
    n_band = int(np.ceil((v[:, 1].max() - y0) / band_h))
    hulls = []
    for k in range(n_band):
        # 띠 경계를 넘는 삼각형을 놓치지 않도록 반 띠씩 넓혀서 껍질을 만든다
        lo_y = y0 + (k - 0.5) * band_h
        m = (samples[:, 1] >= lo_y) & (samples[:, 1] <= lo_y + 2 * band_h)
        hulls.append(convex_hull(samples[m][:, [0, 2]]) if m.any() else None)
    return StandShape(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(), vertices=v, faces=faces,
                      samples=samples, sole_xz=sole_xz, band_h=band_h, hulls=hulls, sample_spacing_m=spacing,
                      band_y0=y0,
                      notes=[f"vertices {len(v)}, triangles {len(faces)}, surface samples {len(samples)}",
                             f"sole samples {len(sole_xz)} (foot weight >= {foot_weight_threshold}, "
                             f"lowest foot y {sole[:, 1].min():+.3f} m + {SOLE_BAND_M} m)",
                             f"collision: convex hull per {band_h} m height band (fills gaps between legs/arms)"])


def load_stand_shape(path: str | Path, model: StandModel, band_h: float = 0.05, spacing: float = 0.02,
                     foot_weight_threshold: float = 0.25) -> StandShape:
    path = Path(path)
    v, faces, fw = _read_npz(path)
    # manifest 외형 경계와 같은 모델·포즈인지 확인 (배율 재적용 금지 → 그대로 같아야 함)
    lo, hi = v.min(0), v.max(0)
    if not (np.allclose(lo, model.local_min, atol=1e-4) and np.allclose(hi, model.local_max, atol=1e-4)):
        raise ManifestError(f"SHAPE_MANIFEST_MISMATCH: shape bounds {lo.round(4)}~{hi.round(4)} != manifest "
                            f"{np.round(model.local_min, 4)}~{np.round(model.local_max, 4)}")
    sh = _build(path, v, faces, fw, band_h, spacing, foot_weight_threshold)
    if abs(v[fw >= foot_weight_threshold][:, 1].min()) > 1e-3:
        raise ManifestError("SHAPE_NO_SOLE: 서기 메시의 발바닥이 anchor 높이(0)에 없음")
    return sh


def load_pose_shape(path: str | Path, render_manifest: dict, band_h: float = 0.05, spacing: float = 0.02,
                    foot_weight_threshold: float = 0.25) -> StandShape:
    """렌더러 --export-shape 결과(포즈 무관). 같은 렌더의 model_manifest.json 경계와 일치해야 한다."""
    path = Path(path)
    v, faces, fw = _read_npz(path)
    nb = render_manifest.get("normalized_local_bounds_m")
    if nb is None or not (np.allclose(v.min(0), nb["min"], atol=1e-3) and np.allclose(v.max(0), nb["max"], atol=1e-3)):
        raise ManifestError("SHAPE_MANIFEST_MISMATCH: shape 와 렌더 manifest 의 경계가 다름")
    return _build(path, v, faces, fw, band_h, spacing, foot_weight_threshold)
