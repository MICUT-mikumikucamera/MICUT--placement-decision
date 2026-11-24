"""기본 서기 후보 생성과 검사.

검사 결과 상태값
- pass / fail: 현재 데이터로 판정 가능
- approx_pass: 명시적 가정(발바닥 크기 등)에 기댄 근사 통과
- guaranteed_in_frame / possibly_cropped / certainly_cropped: 외형 상자 투영 기반 화면 판정
- not_checked / unknown: 현재 데이터·모델로 확인 불가. 통과로 취급하지 않고 그대로 기록

필수 조건(fail 이면 후보 제외): 화면 안 픽셀, 바닥 후보·floor 라벨, 제외 영역 밖, 바닥 높이 일치,
(가정) 발 지지 영역 관측, 관측된 장애물이 외형 상자+여유 안에 없음, 화면 판정(framing.py) fail 아님.

후보 status: eligible(필수 통과·판정 가능) / rejected(필수 실패) / unknown(실패는 없지만 화면 판정이 unknown:
상자 possibly_cropped, 메시가 잘렸지만 95% 이상이라 부위 확인 불가 등). unknown 은 순위·선택에 넣지 않는다.
렌더 보고서(--render-report)가 판정을 확정하면 그 결과로 다시 계산한다.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from micut_inspect import coords as C
from micut_inspect.scene import Scene

from . import framing as FR
from .manifest import StandModel, box_corners_world, horizontal_frame
from .shape import StandShape, hull_distance

# 상자 면: 고정 축과 min(0)/max(1). box_corners_world 의 product 순서와 맞춘다.
_FACES = [(axis, side) for axis in range(3) for side in (0, 1)]


@dataclass
class StandPolicy:
    version: str = "stand_rule_v0.1"
    grid_step_m: float = 0.10
    ground_y_tol_m: float = 0.05          # 기하 후보 규칙 floor_tol_m 과 동일
    ground_xz_tol_m: float = 0.05         # 투영 픽셀에서 다시 읽은 점과 격자점의 수평 차이
    obstacle_clearance_m: float = 0.05    # 외형 상자 수평 확장 여유 (높은 장애물)
    feet_clearance_m: float = 0.10        # 발 지지 영역과 바닥 높이 의심 점(받침·미분류) 사이 여유
    obstacle_pixel_stride: int = 2
    # 가정: 발바닥 크기는 manifest 에 없다. 결과에 assumption 으로 기록된다.
    assumed_sole_length_m: float = 0.24
    assumed_sole_width_m: float = 0.09
    support_samples_per_axis: int = 3
    occluder_depth_margin_m: float = 0.03
    # 메시(shape) 모드: 발바닥 아래 관측 바닥 높이 허용 (지면 접촉 근사), 장애물 최근접 거리 탐색 범위
    sole_floor_tol_m: float = 0.02
    gap_search_m: float = 0.30
    # 화면 잘림은 framing.py 공통 정책(얼굴·몸통·핵심 부위 + 전체 95%, 전신 우선)으로 판정한다.
    # 이전 allow_crop / min_visible_vertex_fraction 정책은 이것으로 대체했다.
    exclude_pixel_rects: list = field(default_factory=list)   # [[u0, v0, u1, v1], ...] 반열림
    exclude_world_xz_circles: list = field(default_factory=list)  # [[x, z, radius], ...]

    @classmethod
    def from_file(cls, path: str | Path | None) -> "StandPolicy":
        if path is None:
            return cls()
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        legacy = {"allow_crop", "min_visible_vertex_fraction"} & set(data)
        if legacy:
            raise ValueError(f"정책 키 {sorted(legacy)} 는 공통 화면 판정({FR.POLICY_VERSION})으로 대체됨. 키를 빼세요")
        unknown = set(data) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"알 수 없는 정책 키: {sorted(unknown)}")
        return cls(**data)


class StandContext:
    """장면 전체에 대해 한 번만 계산하는 값: 월드 점 지도, 허용 바닥 마스크, 장애물 점."""

    def __init__(self, scene: Scene, model: StandModel, policy: StandPolicy, shape: StandShape | None = None):
        self.scene, self.model, self.policy, self.shape = scene, model, policy, shape
        h, w = scene.depth.shape
        vs, us = np.mgrid[0:h, 0:w]
        cam = C.image_to_camera(us + 0.5, vs + 0.5, scene.depth, scene.K)
        self.world = C.camera_to_world(cam, scene.R, scene.t)  # (H, W, 3)
        self.cam_pos = scene.t.copy()

        self.floor_obj_id = scene.object_id("floor")
        floor_c = [i for i, c in scene.candidates.items() if c.kind == "floor"]
        if self.floor_obj_id is None or len(floor_c) != 1:
            raise ValueError("NO_FLOOR: floor 물체 라벨 또는 바닥 후보가 하나로 정해지지 않음")
        self.floor_cand_id = floor_c[0]

        y = self.world[..., 1]
        self.excluded = np.zeros((h, w), bool)
        for u0, v0, u1, v1 in policy.exclude_pixel_rects:
            self.excluded[max(v0, 0):max(v1, 0), max(u0, 0):max(u1, 0)] = True
        for x, z, rad in policy.exclude_world_xz_circles:
            self.excluded |= np.hypot(self.world[..., 0] - x, self.world[..., 2] - z) <= rad
        self.allowed_floor = ((scene.cand_mask == self.floor_cand_id) & (scene.objects_mask == self.floor_obj_id)
                              & scene.depth_valid & (np.abs(y) <= policy.ground_y_tol_m) & ~self.excluded)

        # 관측된 앞면 점만 사용. 두 종류로 나눈다.
        # - 높은 장애물: 바닥보다 높은(Y > tol) 비바닥 점(미분류 포함) 또는 높이가 맞지 않는 floor 라벨 점.
        #   외형 상자 수평 범위 안에 있으면 안 된다.
        # - 바닥 높이 의심 점: |Y| <= tol 인 비바닥 라벨 점(받침·미분류 등). 발 지지 영역 근처에 있으면 안 된다.
        s = policy.obstacle_pixel_stride
        sub = np.zeros_like(scene.depth_valid)
        sub[::s, ::s] = scene.depth_valid[::s, ::s]
        not_floor_label = scene.objects_mask != self.floor_obj_id
        top = model.height_m + policy.obstacle_clearance_m
        raised = sub & (y > policy.ground_y_tol_m) & (y < top)
        low = sub & (((np.abs(y) <= policy.ground_y_tol_m) & not_floor_label) | (y < -policy.ground_y_tol_m))
        self.obstacle_pts, self.obstacle_labels = self.world[raised], scene.objects_mask[raised]
        self.obstacle_cands = scene.cand_mask[raised]
        self.suspicious_pts, self.suspicious_labels = self.world[low], scene.objects_mask[low]

    # ------------------------------------------------------------------
    def project(self, pts_world) -> np.ndarray:
        return C.camera_to_image(C.world_to_camera(pts_world, self.scene.R, self.scene.t), self.scene.K)

    def facing_look_at_camera(self, anchor) -> np.ndarray:
        d = self.cam_pos - np.asarray(anchor, float)
        return horizontal_frame(d)[0]

    def evaluate(self, cid: str, anchor_ref: dict, anchor_world, observed_world=None, pixel_index=None) -> dict:
        """후보 하나를 검사한다. anchor_world 는 Y=0 이어야 한다 (높이 검사는 observed_world 로).
        pixel_index 를 주면(수동 선택) 영역 검사를 그 픽셀에서 한다. 없으면 anchor 투영 픽셀."""
        sc, pol, model = self.scene, self.policy, self.model
        w, h = sc.size
        a = np.asarray(anchor_world, float)
        res = {"id": cid, "anchor_ref": anchor_ref, "anchor_world_m": a.round(4).tolist(),
               "checks": {}, "reasons": [], "warnings": []}
        chk = res["checks"]

        def fail(code):
            res["reasons"].append(code)

        uv = self.project(a)
        if not np.all(np.isfinite(uv)):
            chk["pixel"] = {"status": "fail", "code": "BEHIND_CAMERA"}
            fail("OUTSIDE_IMAGE")
            return self._finish(res)
        ui, vi = C.image_to_index(*uv)
        res["anchor_image_coord"] = uv.round(2).tolist()
        res["anchor_pixel_index"] = [ui, vi]
        if pixel_index is not None:
            ui, vi = pixel_index
        if not (0 <= ui < w and 0 <= vi < h):
            chk["pixel"] = {"status": "fail"}
            fail("OUTSIDE_IMAGE")
            return self._finish(res)
        chk["pixel"] = {"status": "pass"}

        # --- 바닥 영역: 후보 ID 와 물체 ID 는 별도 namespace ---
        cand_id, obj_id = int(sc.cand_mask[vi, ui]), int(sc.objects_mask[vi, ui])
        chk["floor_region"] = {"candidate_id": cand_id, "object_label": sc.object_label(obj_id),
                               "excluded_zone": bool(self.excluded[vi, ui])}
        if not sc.depth_valid[vi, ui]:
            fail("INVALID_DEPTH_PIXEL")
        if cand_id != self.floor_cand_id:
            fail("OUTSIDE_CANDIDATE")
        if obj_id != self.floor_obj_id:
            fail("UNSUPPORTED_OBJECT")
        if self.excluded[vi, ui]:
            fail("EXCLUDED_ZONE")
        chk["floor_region"]["status"] = "fail" if res["reasons"] else "pass"

        # --- 바닥 높이: Y=0 으로 내리기 전 관측 점의 원래 높이와 수평 일치 확인 ---
        obs = self.world[vi, ui] if observed_world is None else np.asarray(observed_world, float)
        dy, dxz = float(obs[1]), float(np.hypot(obs[0] - a[0], obs[2] - a[2]))
        ok = abs(dy) <= pol.ground_y_tol_m and dxz <= pol.ground_xz_tol_m
        chk["ground_height"] = {"status": "pass" if ok else "fail", "observed_y_m": round(dy, 4),
                                "observed_xz_offset_m": round(dxz, 4)}
        if not ok:
            fail("GROUND_HEIGHT_MISMATCH")

        try:
            f = self.facing_look_at_camera(a)
        except ValueError:
            chk["facing"] = {"status": "fail", "rule": "look_at_camera"}
            fail("FACING_UNDEFINED")
            return self._finish(res)
        res["facing_direction_world"] = f.round(4).tolist()
        chk["facing"] = {"status": "pass", "rule": "look_at_camera",
                         "front_axis": model.front_check}

        res["check_mode"] = "mesh" if self.shape is not None else "box"
        chk["support"] = self._support(a, f) if self.shape is None else self._support_mesh(a, f)
        if chk["support"]["unsupported_samples"]:
            fail("INSUFFICIENT_SUPPORT")
        if chk["support"]["suspicious_ground_points_near_feet"]:
            fail("NEAR_SUSPICIOUS_GROUND")
        box_obst = self._obstacles(a, f)
        chk["observed_obstacles"] = box_obst if self.shape is None else self._obstacles_mesh(a, f, box_obst)
        if chk["observed_obstacles"]["status"] == "fail":
            fail("OBSTACLE_IN_ENVELOPE")
        chk["framing_box"] = self._framing(a, f)
        # 공통 화면 판정 (framing.py). 기준 포즈(stand_default)는 손짓이 없어 핵심 부위 = 얼굴·몸통뿐.
        # 메시 모드는 정점 비율, 상자 모드는 상자 투영으로 예측한다 (렌더 전 예측).
        if self.shape is not None:
            chk["framing_mesh"] = fm = self._framing_mesh(a, f)
            chk["framing_policy"] = FR.from_mesh(fm, [], stage="predicted_reference_mesh")
        else:
            chk["framing_policy"] = FR.from_box(chk["framing_box"], [], stage="predicted_reference_box")
        self._apply_framing_verdict(res, chk["framing_policy"])
        chk["screen"] = self._screen_stats(a, f, chk.get("framing_mesh", chk["framing_box"]))

        if self.shape is None:
            chk["unobserved_collision"] = {"status": "unknown",
                                           "note": "물체 뒷면·하부·가려진 공간은 관측되지 않음"}
            chk["body_collision"] = {"status": "not_checked", "note": "manifest body_collision_proxy=null"}
            chk["foot_contact_ik"] = {"status": "not_checked", "note": "렌더 측 고정 포즈, 접촉 IK 없음"}
        else:
            vis = self._visibility(a, f)
            chk["visibility"] = vis
            fr = vis["fractions"]
            unknown = fr["off_image"] + fr["no_depth"]
            # 제품 결정(2026-11-02): 관측면 뒤 공간의 충돌은 합성에서 그 부분이 가려지므로 허용한다.
            # 화면 밖·깊이 없음은 가려진다는 보장이 없으므로 unknown 으로 남긴다.
            if unknown > 0:
                status = "unknown"
            elif fr["hidden"] > 0:
                status = "accepted_occluded"
            else:
                status = "pass"
            chk["unobserved_collision"] = {
                "status": status,
                "hidden_vertex_fraction": fr["hidden"],
                "unknown_vertex_fraction": round(unknown, 4),
                "policy": "hidden_space_collision_accepted (가려진 부분은 합성에서 보이지 않음)",
                "note": "캐릭터 정점이 사진 광선상 관측면 앞(빈 공간 확인)인지 검사. 관측면 뒤 정점은 실제 물체에 "
                        "가려지므로 충돌 여부와 무관하게 허용. 화면 밖·깊이 없음은 확인 불가"}
            obs = chk["observed_obstacles"]
            chk["body_collision"] = {
                "status": "fail" if obs["status"] == "fail" else "pass_observed_points",
                "method": "외형 메시 전체(머리카락·의상 포함) 높이 띠별 볼록 껍질 vs 관측 점",
                "note": "몸 전용 프록시 없음. 외형 메시가 몸보다 크므로 관측 점 기준으로는 보수적. 가려진 구조는 "
                        "unobserved_collision"}
            chk["foot_contact_ik"] = self._foot_contact(chk["support"])
        chk["render_framing"] = {"status": "not_checked"}
        return self._finish(res)

    @staticmethod
    def _apply_framing_verdict(res: dict, v: dict) -> None:
        """화면 판정 결과를 사유에 반영: fail → OUT_OF_FRAME, unknown → unknown 목록 (선택 제외)."""
        res["reasons"] = [r for r in res["reasons"] if r != "OUT_OF_FRAME"]
        res["unknown"] = [u for u in res.get("unknown", []) if u != "FRAMING_UNKNOWN"]
        if v["verdict"] == "fail":
            res["reasons"].append("OUT_OF_FRAME")
        elif v["verdict"] == "unknown":
            res["unknown"].append("FRAMING_UNKNOWN")

    @staticmethod
    def _finish(res: dict) -> dict:
        res["reasons"] = sorted(set(res["reasons"]))
        res["unknown"] = sorted(set(res.get("unknown", [])))
        res["status"] = "rejected" if res["reasons"] else ("unknown" if res["unknown"] else "eligible")
        return res

    @classmethod
    def apply_render_framing(cls, res: dict, rendered: dict) -> dict:
        """렌더 보고서 판정으로 화면 판정을 확정한다. 예측(framing_policy)은 그대로 두고 render_framing 에 기록."""
        res["checks"]["render_framing"] = rendered
        cls._apply_framing_verdict(res, rendered)
        return cls._finish(res)

    # ------------------------------------------------------------------
    def _support(self, a, f, feet_local=None, feet_from: str | None = None) -> dict:
        """가정한 발바닥 직사각형의 표본점이 모두 관측된 허용 바닥 위인지. 물리 지지 보증 아님.
        feet_local: [[x(오른쪽), z(앞)], ...] 포즈별 발 접촉점 (좌우 확정). 없으면 manifest 오프셋(좌우 부호 미확정)."""
        pol, model = self.policy, self.model
        _, r = horizontal_frame(f)
        if feet_local is not None:
            offs, signed = [[float(x), float(z)] for x, z in feet_local], True
        else:
            offs, signed = model.foot_offsets_local or [[0.0, 0.0]], False
        n = pol.support_samples_per_axis
        lat = np.linspace(-pol.assumed_sole_width_m / 2, pol.assumed_sole_width_m / 2, n)
        fwd = np.linspace(-pol.assumed_sole_length_m / 2, pol.assumed_sole_length_m / 2, n)
        pts = []
        for lateral, forward in offs:
            signs = (1,) if signed or lateral <= 1e-6 else (-1, 1)  # 좌우 부호 미확정 → 양쪽
            for sign in signs:
                for dl in lat:
                    for df in fwd:
                        pts.append(a + (sign * lateral + dl) * r + (forward + df) * f)
        pts = np.array(pts)
        uv = self.project(pts)
        w, h = self.scene.size
        bad = 0
        for (u, v), p in zip(uv, pts):
            if not np.all(np.isfinite([u, v])):
                bad += 1
                continue
            ui, vi = C.image_to_index(u, v)
            if not (0 <= ui < w and 0 <= vi < h) or not self.allowed_floor[vi, ui]:
                bad += 1
                continue
            o = self.world[vi, ui]
            if np.hypot(o[0] - p[0], o[2] - p[2]) > self.policy.ground_xz_tol_m:
                bad += 1  # 다른 표면이 앞을 가려 실제 바닥점이 관측되지 않음
        # 발 영역(양발 직사각형 합집합을 감싸는 좌우 대칭 직사각형) 주변의 바닥 높이 의심 점 (받침·미분류·바닥 아래 반사)
        half_lat = max((abs(o[0]) for o in offs), default=0.0) + pol.assumed_sole_width_m / 2
        fwd_lo = min(o[1] for o in offs) - pol.assumed_sole_length_m / 2
        fwd_hi = max(o[1] for o in offs) + pol.assumed_sole_length_m / 2
        d = self.suspicious_pts - a
        lx, lz = np.abs(d @ r), d @ f
        gap = np.hypot(np.maximum(lx - half_lat, 0), np.maximum(np.maximum(fwd_lo - lz, lz - fwd_hi), 0))
        near = gap <= pol.feet_clearance_m
        near_labels = {self.scene.object_label(int(i)): int((self.suspicious_labels[near] == i).sum())
                       for i in np.unique(self.suspicious_labels[near])}
        status = "fail" if bad or near.any() else "approx_pass"
        return {"status": status, "samples": len(pts), "unsupported_samples": bad,
                "suspicious_ground_points_near_feet": int(near.sum()), "suspicious_labels": near_labels,
                "nearest_suspicious_gap_m": round(float(gap.min()), 3) if len(gap) else None,
                "feet_clearance_m": pol.feet_clearance_m,
                "assumption": {"sole_length_m": pol.assumed_sole_length_m, "sole_width_m": pol.assumed_sole_width_m,
                               "foot_offsets_from": feet_from or "manifest foot_contact_points (스냅샷 역산, 접촉점)",
                               "foot_offsets_local_xz": [[round(x, 4), round(z, 4)] for x, z in offs]},
                "note": "관측 바닥 표본·받침/미분류 여유 검사. 발바닥 실제 면적·접지·IK 미검증, "
                        "마스크로 잡히지 않은 반사 받침은 제거 보장 못함"}

    def _obstacles(self, a, f, lo=None, hi=None, envelope: str | None = None) -> dict:
        """관측된 비바닥 점이 외형 상자 수평 범위+여유 안(높이 0~키+여유)에 있는지.
        카메라 앞쪽에서 가리기만 하는 물체는 상자 밖이므로 충돌로 세지 않는다.
        lo/hi: 포즈별 외형 상자 (없으면 기준 포즈 manifest 상자)."""
        model, pol = self.model, self.policy
        lo = model.local_min if lo is None else np.asarray(lo, float)
        hi = model.local_max if hi is None else np.asarray(hi, float)
        _, r = horizontal_frame(f)
        d = self.obstacle_pts - a
        lx, lz = d @ r, d @ f
        c = pol.obstacle_clearance_m
        dx = np.maximum(np.maximum(lo[0] - lx, lx - hi[0]), 0)
        dz = np.maximum(np.maximum(lo[2] - lz, lz - hi[2]), 0)
        dist = np.hypot(dx, dz)
        inside = dist <= c
        labels = {}
        for lab in np.unique(self.obstacle_labels[inside]):
            labels[self.scene.object_label(int(lab))] = int((self.obstacle_labels[inside] == lab).sum())
        nearest = float(dist.min()) if len(dist) else float("inf")
        return {"status": "fail" if inside.any() else "pass", "points_in_envelope": int(inside.sum()),
                "labels_in_envelope": labels, "nearest_obstacle_gap_m": round(nearest, 3),
                "clearance_m": c, "envelope": envelope or "appearance box (hair/costume/hands) footprint",
                "note": "관측된 앞면 점만 검사. 가려진 구조는 unobserved_collision 참고"}

    # ------------------------------------------------------------------ 메시(shape) 모드
    def _local(self, pts, a, f):
        _, r = horizontal_frame(f)
        d = pts - a
        return d @ r, d[:, 1], d @ f

    def _support_mesh(self, a, f) -> dict:
        """실제 발바닥 정점(2cm 격자) 표본이 관측 허용 바닥 위인지 + 표본 아래 관측 바닥 높이."""
        pol, sh = self.policy, self.shape
        sole = np.column_stack([sh.sole_xz[:, 0], np.zeros(len(sh.sole_xz)), sh.sole_xz[:, 1]])
        pts = sh.to_world(sole, a, f)
        uv = self.project(pts)
        w, h = self.scene.size
        bad, ys = 0, []
        for (u, v), p in zip(uv, pts):
            if not np.all(np.isfinite([u, v])):
                bad += 1
                continue
            ui, vi = C.image_to_index(u, v)
            if not (0 <= ui < w and 0 <= vi < h) or not self.allowed_floor[vi, ui]:
                bad += 1
                continue
            o = self.world[vi, ui]
            if np.hypot(o[0] - p[0], o[2] - p[2]) > pol.ground_xz_tol_m:
                bad += 1
                continue
            ys.append(float(o[1]))
        lx, _, lz = self._local(self.suspicious_pts, a, f)
        sx, sz = sh.sole_xz[:, 0], sh.sole_xz[:, 1]
        reach = pol.gap_search_m
        m = (lx > sx.min() - reach) & (lx < sx.max() + reach) & (lz > sz.min() - reach) & (lz < sz.max() + reach)
        gap = np.full(len(lx), np.inf)
        if m.any():
            q = np.column_stack([lx[m], lz[m]])
            gap[m] = np.min(np.linalg.norm(q[:, None] - sh.sole_xz[None], axis=2), 1)
        near = gap <= pol.feet_clearance_m
        near_labels = {self.scene.object_label(int(i)): int((self.suspicious_labels[near] == i).sum())
                       for i in np.unique(self.suspicious_labels[near])}
        nearest = float(gap.min()) if len(gap) else np.inf
        return {"status": "fail" if bad or near.any() else "approx_pass", "samples": len(pts),
                "unsupported_samples": bad, "suspicious_ground_points_near_feet": int(near.sum()),
                "suspicious_labels": near_labels,
                "nearest_suspicious_gap_m": round(nearest, 3) if np.isfinite(nearest) else reach,
                "nearest_gap_is_lower_bound": not np.isfinite(nearest),
                "feet_clearance_m": pol.feet_clearance_m,
                "floor_y_under_soles_m": [round(min(ys), 4), round(max(ys), 4)] if ys else None,
                "sole_source": "mesh foot-group vertices (렌더러 sole_anchor 와 같은 규칙)",
                "note": "관측 바닥 표본·받침/미분류 여유 검사. 마스크로 잡히지 않은 반사 받침은 제거 보장 못함"}

    def _obstacles_mesh(self, a, f, box: dict | None, exclude=None, clearance: float | None = None) -> dict:
        """관측된 높은 점이 외형 메시의 높이 띠별 볼록 껍질 + 여유 안에 있는지.
        exclude: obstacle_pts 와 같은 길이의 bool. 지지면(앉는 좌판)처럼 닿아도 되는 점을 뺀다."""
        sh, pol = self.shape, self.policy
        clearance = pol.obstacle_clearance_m if clearance is None else clearance
        lx, ly, lz = self._local(self.obstacle_pts, a, f)
        reach = pol.gap_search_m
        lo, hi = sh.vertices.min(0), sh.vertices.max(0)
        m = ((lx > lo[0] - reach) & (lx < hi[0] + reach) & (lz > lo[2] - reach) & (lz < hi[2] + reach)
             & (ly > lo[1] - reach) & (ly < hi[1] + reach))
        if exclude is not None:
            m &= ~exclude
        dist = np.full(len(lx), np.inf)
        idx = np.flatnonzero(m)
        bands = sh.band_index(ly[idx])
        for b in np.unique(bands):
            sel = idx[bands == b]
            dist[sel] = hull_distance(sh.hulls[b], np.column_stack([lx[sel], lz[sel]]))
        inside = dist <= clearance
        labels = {self.scene.object_label(int(i)): int((self.obstacle_labels[inside] == i).sum())
                  for i in np.unique(self.obstacle_labels[inside])}
        nearest = float(dist.min()) if len(dist) else np.inf
        out = {"status": "fail" if inside.any() else "pass", "points_in_envelope": int(inside.sum()),
               "labels_in_envelope": labels,
               "nearest_obstacle_gap_m": round(nearest, 3) if np.isfinite(nearest) else reach,
               "nearest_gap_is_lower_bound": not np.isfinite(nearest),
               "clearance_m": clearance,
               "envelope": f"mesh convex hull per {sh.band_h} m height band (hair/costume/hands 포함)",
               "note": "관측된 앞면 점만 검사. 가려진 구조는 unobserved_collision 참고"}
        if box is not None:
            out["box_envelope_result"] = {k: box[k] for k in ("status", "points_in_envelope", "labels_in_envelope",
                                                               "nearest_obstacle_gap_m")}
        if inside.any():
            out["hit_height_range_m"] = [round(float(ly[inside].min()), 3), round(float(ly[inside].max()), 3)]
        return out

    def _framing_mesh(self, a, f) -> dict:
        """렌더러 projection_report 와 같은 기준: 모든 정점 투영 bbox 가 [0,W]x[0,H] 안."""
        w, h = self.scene.size
        pts = self.shape.to_world(self.shape.vertices, a, f)
        cam = C.world_to_camera(pts, self.scene.R, self.scene.t)
        out = {"method": "mesh vertex projection (렌더러 projection_report 와 같은 정점·기준)"}
        if np.any(cam[:, 2] <= 0):
            out.update(status="cropped", vertices_behind_camera=int((cam[:, 2] <= 0).sum()))
            return out
        uv = C.camera_to_image(cam, self.scene.K)
        lo, hi = uv.min(0), uv.max(0)
        margins = {"left": lo[0], "right": w - hi[0], "top": lo[1], "bottom": h - hi[1]}
        out["bbox_px"] = {"min": lo.round(2).tolist(), "max": hi.round(2).tolist()}
        out["margins_px"] = {k: round(float(v), 1) for k, v in margins.items()}
        out["overflow_px"] = round(float(max(0.0, *(-v for v in margins.values()))), 1)
        out["status"] = "in_frame" if all(v >= 0 for v in margins.values()) else "cropped"
        vis = (uv[:, 0] >= 0) & (uv[:, 0] <= w) & (uv[:, 1] >= 0) & (uv[:, 1] <= h)
        head = self.shape.vertices[:, 1] >= self.shape.vertices[:, 1].max() - 0.25
        out["visible_vertex_fraction"] = round(float(vis.mean()), 4)
        out["head_visible_fraction"] = round(float(vis[head].mean()), 4)
        return out

    def vertex_classes(self, a, f) -> tuple:
        """정점마다 사진 깊이와 비교한 분류 (오버레이·합성용)."""
        sc, sh, mg = self.scene, self.shape, self.policy.occluder_depth_margin_m
        w, h = sc.size
        cam = C.world_to_camera(sh.to_world(sh.vertices, a, f), sc.R, sc.t)
        uv = C.camera_to_image(cam, sc.K)
        cls = np.full(len(cam), "off_image", dtype=object)
        ok = np.all(np.isfinite(uv), 1)
        ui = np.floor(np.where(ok, uv[:, 0], -1)).astype(int)
        vi = np.floor(np.where(ok, uv[:, 1], -1)).astype(int)
        inside = ok & (ui >= 0) & (ui < w) & (vi >= 0) & (vi < h)
        uu, vv = ui[inside], vi[inside]
        dz = np.where(sc.depth_valid[vv, uu], sc.depth[vv, uu], np.nan) - cam[inside, 2]
        sub = np.full(inside.sum(), "no_depth", dtype=object)
        sub[dz > mg] = "free"
        sub[np.abs(dz) <= mg] = "surface"
        sub[dz < -mg] = "hidden"
        cls[inside] = sub
        lab = np.full(len(cam), -1)
        lab[inside] = sc.objects_mask[vv, uu]
        return cls, lab, uv

    def _visibility(self, a, f) -> dict:
        """정점마다 사진 깊이와 비교: free(관측면 앞, 빈 공간 확인) / surface(관측면과 margin 이내) /
        hidden(관측면 뒤: 실제 물체에 가려짐, 그 뒤 공간은 미관측) / off_image / no_depth.
        정점 수 비율이며 면적 비율이 아니다."""
        sc, sh = self.scene, self.shape
        cls, lab, _ = self.vertex_classes(a, f)
        n = len(cls)
        frac = {k: round(float((cls == k).sum() / n), 4) for k in ("free", "surface", "hidden", "off_image", "no_depth")}

        def labels(mask):
            return {sc.object_label(int(i)): int(((lab == i) & mask).sum()) for i in np.unique(lab[mask]) if i >= 0}
        head = sh.vertices[:, 1] >= sh.vertices[:, 1].max() - 0.25
        above_feet = sh.vertices[:, 1] > 0.05
        return {"status": "measured", "fractions": frac,
                "hidden_by": labels(cls == "hidden"),
                "surface_contact_above_feet": labels((cls == "surface") & above_feet),
                "head_hidden_fraction": round(float((cls[head] == "hidden").sum() / max(head.sum(), 1)), 3),
                "depth_margin_m": self.policy.occluder_depth_margin_m, "unit": "vertex fraction (not area)",
                "note": "hidden 은 실제 물체 뒤 부분 가림(허용, 합성 시 가려야 함). 충돌 판정은 body_collision"}

    def _foot_contact(self, support: dict) -> dict:
        ys, tol = support.get("floor_y_under_soles_m"), self.policy.sole_floor_tol_m
        if ys is None:
            return {"status": "unknown", "note": "발바닥 아래 관측 바닥 없음"}
        dev = max(abs(ys[0]), abs(ys[1]))
        return {"status": "approx_pass" if dev <= tol else "warn", "max_floor_deviation_m": round(dev, 4),
                "tolerance_m": tol,
                "note": "고정 서기 포즈(양 발바닥 동일 평면)와 발 아래 관측 바닥 높이 비교. 접촉 IK 없음 — "
                        "바닥이 tol 이상 기울거나 울퉁불퉁하면 뜨거나 묻힘"}

    def _framing(self, a, f) -> dict:
        return box_framing(self.scene, self.model, a, f)

    def _screen_stats(self, a, f, framing) -> dict:
        """Jev·규칙 요약용 화면 통계. 모두 2D 근사이며 충돌·가림 판정이 아니다."""
        sc, w, h = self.scene, *self.scene.size
        out = {}
        if "bbox_px" in framing:
            lo, hi = framing["bbox_px"]["min"], framing["bbox_px"]["max"]
            u0, v0 = max(int(lo[0]), 0), max(int(lo[1]), 0)
            u1, v1 = min(int(np.ceil(hi[0])), w), min(int(np.ceil(hi[1])), h)
            if u1 > u0 and v1 > v0:
                region = sc.objects_mask[v0:v1, u0:u1]
                n = region.size
                out["box_overlap_2d"] = {sc.object_label(int(i)): round(float((region == i).sum() / n), 3)
                                         for i in sorted(sc.objects) if sc.objects[i]["label"] != "floor"}
                corners = box_corners_world(self.model, a, f)
                zmin = C.world_to_camera(corners, sc.R, sc.t)[:, 2].min()
                occ = sc.depth[v0:v1, u0:u1] < zmin - self.policy.occluder_depth_margin_m
                out["occluder_fraction_lower_bound"] = round(float(occ.mean()), 3)
        ua = self.project(a)[0]
        out["anchor_u_bin"] = ["left", "center-left", "center", "center-right", "right"][
            int(np.clip(ua / w * 5, 0, 4))]
        return out


# ----------------------------------------------------------------------
def box_framing(scene, model: StandModel, a, f, method: str | None = None) -> dict:
    """외형 상자(model.local_min/max) 8 꼭짓점 투영 화면 판정. StandContext._framing 과 포즈별 상자가 같이 쓴다.
    상자는 정점 AABB 라 bbox 는 실제 정점 bbox 를 감싼다(같거나 큼)."""
    w, h = scene.size
    corners = box_corners_world(model, a, f)
    cam = C.world_to_camera(corners, scene.R, scene.t)
    out = {"method": method or "manifest appearance box projection (보수적 근사, 렌더 정점 bbox 아님)"}
    if np.any(cam[:, 2] <= 0):
        out.update(status="possibly_cropped", corners_behind_camera=int((cam[:, 2] <= 0).sum()))
        return out
    uv = C.camera_to_image(cam, scene.K)
    lo, hi = uv.min(0), uv.max(0)
    margins = {"left": lo[0], "right": w - hi[0], "top": lo[1], "bottom": h - hi[1]}
    out["bbox_px"] = {"min": lo.round(2).tolist(), "max": hi.round(2).tolist()}
    out["margins_px"] = {k: round(float(v), 1) for k, v in margins.items()}
    out["overflow_px"] = round(float(max(0.0, *(-v for v in margins.values()))), 1)
    if all(v >= 0 for v in margins.values()):
        out["status"] = "guaranteed_in_frame"
        return out
    # 정점 AABB 이므로 메시는 상자의 각 면에 닿는다. 한 면이 통째로 화면 밖이면 잘림 확정.
    idx = np.array(list(np.ndindex(2, 2, 2)))
    cut = []
    for axis, side in _FACES:
        if axis == 0 and not model.x_symmetric:
            continue
        if axis == 2 and model.front_check != "verified_against_manifest_snapshot":
            continue
        fu, fv = uv[idx[:, axis] == side].T
        if (fu < 0).all() or (fu > w).all() or (fv < 0).all() or (fv > h).all():
            cut.append(f"{'xyz'[axis]}_{'max' if side else 'min'}")
    out["status"] = "certainly_cropped" if cut else "possibly_cropped"
    if cut:
        out["faces_fully_outside"] = cut
    return out


def grid_candidates(ctx: StandContext) -> list[dict]:
    """허용 바닥 점의 월드 XZ 범위 안에서 격자점을 결정적으로 만든다.
    격자는 원점 기준 정수 배수(step)라 입력 순서와 무관하다. ID 는 격자 인덱스(cm)로 정한다."""
    step = ctx.policy.grid_step_m
    pts = ctx.world[ctx.allowed_floor]
    if len(pts) == 0:
        return []
    ix = range(int(np.ceil(pts[:, 0].min() / step)), int(np.floor(pts[:, 0].max() / step)) + 1)
    iz = range(int(np.ceil(pts[:, 2].min() / step)), int(np.floor(pts[:, 2].max() / step)) + 1)
    cm = int(round(step * 100))
    out = []
    for i in ix:
        for k in iz:
            a = np.array([i * step, 0.0, k * step])
            cid = f"stand_c{ctx.floor_cand_id}_x{i * cm:+04d}_z{k * cm:+04d}"
            ref = {"kind": "grid", "rule": ctx.policy.version, "grid_step_m": step, "grid_index_xz": [i, k]}
            out.append(ctx.evaluate(cid, ref, a))
    return out


def manual_candidate(ctx: StandContext, u_idx: int, v_idx: int) -> dict:
    """수동 선택 픽셀 → 관측 월드 점 → (높이 검사 후) Y=0 발 기준점."""
    w, h = ctx.scene.size
    cid = f"manual_u{u_idx}_v{v_idx}"
    ref = {"kind": "manual_pixel", "pixel_index": [u_idx, v_idx], "pixel_center_rule": "+0.5"}
    if not (0 <= u_idx < w and 0 <= v_idx < h):
        return {"id": cid, "anchor_ref": ref, "status": "rejected", "reasons": ["OUTSIDE_IMAGE"], "checks": {},
                "warnings": []}
    if not ctx.scene.depth_valid[v_idx, u_idx]:
        return {"id": cid, "anchor_ref": ref, "status": "rejected", "reasons": ["INVALID_DEPTH_PIXEL"],
                "checks": {}, "warnings": []}
    obs = ctx.world[v_idx, u_idx]
    res = ctx.evaluate(cid, ref, np.array([obs[0], 0.0, obs[2]]), observed_world=obs,
                       pixel_index=(u_idx, v_idx))
    res["observed_world_m"] = obs.round(4).tolist()
    if res.get("anchor_pixel_index") not in (None, [u_idx, v_idx]):
        res["warnings"].append(f"Y=0 투영 픽셀 {res['anchor_pixel_index']} 이 선택 픽셀과 다름 (높이 차)")
    return res


def policy_dict(policy: StandPolicy) -> dict:
    return asdict(policy)
