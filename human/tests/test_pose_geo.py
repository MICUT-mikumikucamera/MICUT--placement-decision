"""pose.py 월드 좌표 계산 검증 (sample1 기하 결과 사용).
실행: .venv\\Scripts\\python tests/test_pose_geo.py [기하 결과 폴더]
      기본값 ref/MICUT--placement-decision-data = MICUT--placement-decision 저장소의 data/ 폴더와 같은 내용
"""
import json, sys
from pathlib import Path

import numpy as np
from PIL import Image
import sys; sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 저장소 루트의 모듈(pose, candidates …)을 불러옴
from pose import ray_hit_floor, to_world, SOLES, L_HIP, R_HIP

GEO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "ref" / "MICUT--placement-decision-data"
info = json.loads((GEO / "spatial_info.json").read_text(encoding="utf-8"))
K, plane = info["camera"], info["ground_plane"]
n, d = np.array(plane["normal_cam"]), plane["d"]
R, t = np.array(plane["cam_to_world"]["R"]), np.array(plane["cam_to_world"]["t"])
depth = np.load(GEO / "depth.npy")

# 1) 실제 바닥 후보 픽셀: 광선∩바닥 vs depth.npy 역투영 (micut-depth unproject와 같은 식, 픽셀 중심 +0.5)
cand = np.asarray(Image.open(GEO / "candidates.png"))
v, u = np.where(cand == 1)
idx = np.random.default_rng(0).choice(len(u), 2000, replace=False)
uv = np.c_[u[idx] + 0.5, v[idx] + 0.5]
z = depth[v[idx], u[idx]]
from_depth = np.c_[(uv[:, 0] - K["cx"]) * z / K["fx"], (uv[:, 1] - K["cy"]) * z / K["fy"], z] @ R.T + t
from_ray = ray_hit_floor(uv, K, n, d) @ R.T + t
assert np.abs(from_ray[:, 1]).max() < 1e-3, np.abs(from_ray[:, 1]).max()  # spatial_info의 R·n 반올림 오차만큼
err = np.linalg.norm(from_ray - from_depth, axis=1)
assert np.median(err) < 0.05, np.median(err)  # 바닥 후보 기준(±5cm)과 같은 허용치

# 2) 가짜 사람: 월드 (0.2, 0, 0.8)에 카메라를 보고 선 자세 → 픽셀·MediaPipe 형식으로 만든 뒤 되찾기
jw = np.tile([0.0, 1.0, 0.0], (33, 1))
jw[[11, 12]] = [[0.18, 1.4, 0], [-0.18, 1.4, 0]]          # 왼어깨가 +X = 카메라를 보고 섬
jw[[23, 24]] = [[0.1, 0.9, 0], [-0.1, 0.9, 0]]
jw[[29, 30, 31, 32]] = [[0.1, 0, 0.05], [-0.1, 0, 0.05], [0.1, 0, -0.1], [-0.1, 0, -0.1]]
jw += [0.2, 0, 0.8]
cam = (jw - t) @ R                                      # p_cam = R.T @ (p_world - t)
uv_p = np.c_[cam[:, 0] / cam[:, 2] * K["fx"] + K["cx"], cam[:, 1] / cam[:, 2] * K["fy"] + K["cy"]]
hip = (jw[L_HIP] + jw[R_HIP]) / 2
mp_world = (jw - hip) @ R                               # 카메라 축, 엉덩이 원점
fake_depth = np.full_like(depth, ((hip - t) @ R)[2])
out = to_world(mp_world, uv_p, K, plane, fake_depth)
assert np.allclose(out["anchor_position"], [0.2, 0, 0.8 - 0.025], atol=1e-3), out["anchor_position"]
assert np.allclose(out["facing_direction"], [0, 0, -1], atol=1e-3), out["facing_direction"]
assert np.allclose(out["joints_world"], jw, atol=1e-3)
assert abs(out["check"]["hip_depth_diff_m"]) < 1e-3, out["check"]
print("pose geo OK  floor median err", round(float(np.median(err)), 4), "m")
