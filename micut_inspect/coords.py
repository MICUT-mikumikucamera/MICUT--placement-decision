"""좌표 변환.

용어 규약
- 픽셀 인덱스 (u_idx, v_idx): 정수. 배열 접근은 arr[v_idx, u_idx].
- 이미지 좌표 (u, v): 연속값. 픽셀 (u_idx, v_idx)의 중심은 (u_idx + 0.5, v_idx + 0.5).
  +0.5 는 index_to_image 에서만 더한다. 이미지 좌표를 받는 함수는 다시 더하지 않는다.
- 카메라 좌표: m, x 오른쪽 / y 아래 / z 정면. 깊이 = 카메라 z (직선거리 아님).
- 월드 좌표: m, X 오른쪽 / Y 위 / Z 앞, 바닥 Y=0. p_world = R @ p_cam + t.
  R 은 축 반전을 포함할 수 있어(det ≈ -1) 회전으로 가정하지 않는다. 역변환은 R.T 사용.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Intrinsics:
    fx: float
    fy: float
    cx: float
    cy: float


def index_to_image(u_idx: int, v_idx: int) -> tuple[float, float]:
    """픽셀 인덱스 → 픽셀 중심의 연속 이미지 좌표."""
    return u_idx + 0.5, v_idx + 0.5


def image_to_index(u: float, v: float) -> tuple[int, int]:
    """연속 이미지 좌표 → 그 점을 포함하는 픽셀 인덱스. 범위 검사는 호출자 책임."""
    return math.floor(u), math.floor(v)


def image_to_camera(u, v, z, K: Intrinsics) -> np.ndarray:
    """연속 이미지 좌표 + 카메라 z → 카메라 좌표 (..., 3). 배열 입력 지원."""
    u, v, z = np.broadcast_arrays(np.asarray(u, float), np.asarray(v, float), np.asarray(z, float))
    x = (u - K.cx) * z / K.fx
    y = (v - K.cy) * z / K.fy
    return np.stack([x, y, z], axis=-1)


def camera_to_image(p_cam, K: Intrinsics) -> np.ndarray:
    """카메라 좌표 (..., 3) → 연속 이미지 좌표 (..., 2). z <= 0 인 점은 NaN."""
    p = np.asarray(p_cam, float)
    z = p[..., 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        u = np.where(z > 0, K.fx * p[..., 0] / z + K.cx, np.nan)
        v = np.where(z > 0, K.fy * p[..., 1] / z + K.cy, np.nan)
    return np.stack([u, v], axis=-1)


def camera_to_world(p_cam, R: np.ndarray, t: np.ndarray) -> np.ndarray:
    return np.asarray(p_cam, float) @ R.T + t


def world_to_camera(p_world, R: np.ndarray, t: np.ndarray) -> np.ndarray:
    return (np.asarray(p_world, float) - t) @ R
