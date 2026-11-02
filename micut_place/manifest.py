"""stand_model_manifest.json 로더.

normalized_local_bounds_m 는 1.58m 목표 키와 균일 배율이 이미 반영된 외형 경계다.
applied_uniform_scale 을 다시 곱하지 않는다. 머리카락·의상·손을 포함하며 몸 충돌 프록시가 아니다.

로컬 축: +Y 위, +Z 캐릭터 앞(렌더 측 표기). 앞 방향 부호는 manifest 의 배치 스냅샷
(anchor_position, facing_direction_geometry, world_bounds_geometry_m)으로 대조한다.
"""
from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SIZE_TOL_M = 1e-6
SNAPSHOT_TOL_M = 1e-3


class ManifestError(ValueError):
    def __init__(self, message: str):
        super().__init__(f"[INVALID_MODEL_MANIFEST] {message}")
        self.code = "INVALID_MODEL_MANIFEST"


@dataclass(frozen=True)
class StandModel:
    path: Path
    sha256: str
    model_id: str
    pose_id: str
    height_m: float
    local_min: np.ndarray        # (3,) m, 배율 적용 완료
    local_max: np.ndarray
    x_symmetric: bool            # 좌우 부호를 몰라도 되는지 (|min x| == max x)
    front_check: str             # verified_against_manifest_snapshot | not_checked
    foot_offsets_local: list     # [[lateral, forward], ...] 접촉점(면적 아님), 스냅샷에서 역산
    notes: list = field(default_factory=list)


def horizontal_frame(facing) -> tuple[np.ndarray, np.ndarray]:
    """수평 앞 방향 f 와 그에 수직인 수평 축 r. r 의 부호(캐릭터 좌/우)는 확정하지 않는다."""
    f = np.asarray(facing, float).copy()
    f[1] = 0.0
    n = np.hypot(f[0], f[2])
    if n < 1e-8:
        raise ValueError("FACING_UNDEFINED: 수평 방향을 정할 수 없음")
    f /= n
    return f, np.array([f[2], 0.0, -f[0]])


def box_corners_world(model: StandModel, anchor, facing) -> np.ndarray:
    """외형 상자 8 꼭짓점 (8, 3). 순서: itertools.product(x∈{min,max}, y, z)."""
    f, r = horizontal_frame(facing)
    a = np.asarray(anchor, float)
    up = np.array([0.0, 1.0, 0.0])
    return np.array([a + x * r + y * up + z * f
                     for x, y, z in itertools.product(*zip(model.local_min, model.local_max))])


def load_stand_model(path: str | Path, expected_height_m: float = 1.58) -> StandModel:
    p = Path(path)
    raw = p.read_bytes()
    m = json.loads(raw.decode("utf-8-sig"))
    for key, want in {"unit": "m", "pose_id": "stand_default", "anchor_type": "feet_center_on_ground"}.items():
        if m.get(key) != want:
            raise ManifestError(f"{key}={m.get(key)!r}, 기대값 {want!r}")
    if abs(float(m.get("target_height_m", -1)) - expected_height_m) > SIZE_TOL_M:
        raise ManifestError(f"target_height_m={m.get('target_height_m')} != 합의값 {expected_height_m} (임의 배율 변경 금지)")
    b = m.get("normalized_local_bounds_m") or {}
    try:
        lo, hi, size = (np.asarray(b[k], float) for k in ("min", "max", "size"))
    except (KeyError, TypeError, ValueError):
        raise ManifestError("normalized_local_bounds_m.min/max/size 누락")
    if lo.shape != (3,) or hi.shape != (3,) or size.shape != (3,) or not np.all(np.isfinite([lo, hi, size])):
        raise ManifestError("normalized_local_bounds_m 형식 오류")
    if np.abs((hi - lo) - size).max() > SIZE_TOL_M:
        raise ManifestError(f"size != max-min (차이 {np.abs((hi - lo) - size).max():.2e} > {SIZE_TOL_M})")
    if abs(lo[1]) > SIZE_TOL_M or abs(hi[1] - expected_height_m) > SIZE_TOL_M:
        raise ManifestError(f"bounds Y 범위 [{lo[1]}, {hi[1]}] 가 [0, {expected_height_m}] 가 아님")
    if not (lo[2] < 0 < hi[2] and lo[0] < 0 < hi[0]):
        raise ManifestError("anchor 가 외형 상자 수평 범위 안에 있지 않음")

    notes = ["normalized_local_bounds_m 사용, applied_uniform_scale 재적용 안 함",
             "외형 경계(머리카락·의상·손 포함), 몸 충돌 프록시 아님 (body_collision_proxy=null)"]
    x_sym = abs(lo[0] + hi[0]) <= SIZE_TOL_M
    if not x_sym:
        # 좌우 부호를 확정하지 못하므로 양쪽을 합친 대칭 상자로 보수 처리
        ext = max(-lo[0], hi[0])
        lo, hi = lo.copy(), hi.copy()
        lo[0], hi[0] = -ext, ext
        notes.append("X 비대칭: 좌우 부호 미확정이라 대칭 합집합 상자 사용")

    model = StandModel(p, hashlib.sha256(raw).hexdigest(), m.get("model_id", "?"), m["pose_id"],
                       float(m["target_height_m"]), lo, hi, x_sym, "not_checked", [], notes)

    # --- 앞 방향 부호 대조: 스냅샷 배치를 재구성해 world_bounds 와 비교 ---
    front = "not_checked"
    snap_a, snap_f, wb = m.get("anchor_position"), m.get("facing_direction_geometry"), m.get("world_bounds_geometry_m")
    if snap_a and snap_f and wb:
        f, _ = horizontal_frame(snap_f)
        if min(abs(f[0]), abs(f[2])) < 1e-9:  # 축 정렬 방향일 때만 AABB 비교가 정확
            c = box_corners_world(model, snap_a, snap_f)
            err = max(np.abs(c.min(0) - wb["min"]).max(), np.abs(c.max(0) - wb["max"]).max())
            if err <= SNAPSHOT_TOL_M:
                front = "verified_against_manifest_snapshot"
            else:
                raise ManifestError(f"스냅샷 world_bounds 와 로컬 +Z=앞 해석이 불일치 (오차 {err:.4f} m)")
    if front == "not_checked":
        notes.append("앞 방향 부호 미검증: 앞뒤 비대칭 상자 결과는 근사")

    # --- 발 접촉점 로컬 오프셋 (스냅샷 월드 좌표를 그대로 재사용하지 않고 역산) ---
    feet = m.get("foot_contact_points_geometry_m") or {}
    offsets = []
    if snap_a and snap_f and feet:
        f, r = horizontal_frame(snap_f)
        for pt in feet.values():
            d = np.asarray(pt, float) - np.asarray(snap_a, float)
            offsets.append([abs(float(d @ r)), float(d @ f)])  # 좌우 부호 미확정 → 절댓값
    return StandModel(p, model.sha256, model.model_id, model.pose_id, model.height_m, lo, hi,
                      x_sym, front, offsets, notes)
