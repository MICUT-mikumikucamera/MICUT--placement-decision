"""착석(sit_default) 후보 생성과 검사.

좌석 후보(candidates.seats[], 파이프라인이 찾은 평평한 면) 위에 골반 접촉점(pelvis_seat_contact)을 놓는다.
- 방향: 좌판 수평 긴 축에 수직인 두 방향(world_direction). 등받이 판단은 하지 않는다 (v0.1: 등받이 없는 벤치 기준)
- 기준점: 좌판 앞 가장자리에서 pelvis_from_front_edge_m 안쪽, 긴 축을 따라 step_m 간격. Y = 지지 표본의 관측 좌판 높이
- 메시 검사(--shape): 렌더러가 같은 포즈로 내보낸 shape.npz + model_manifest.json(발 접촉점·몸 캡슐) 사용.
  좌판 높이가 같으면 포즈(다리 IK)가 같으므로, 한 좌석의 후보는 같은 shape 를 회전·이동해 쓴다.

검사 상태값은 stand.py 와 같다 (pass / fail / approx_pass / unknown / not_checked / accepted_occluded).
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from micut_inspect import coords as C

from .manifest import horizontal_frame
from . import framing as FR
from .stand import StandContext


@dataclass
class SitPolicy:
    version: str = "sit_rule_v0.1"
    pose_id: str = "sit_default"
    step_m: float = 0.10
    seat_y_tol_m: float = 0.04             # 지지 표본의 높이가 좌판 높이와 다를 수 있는 범위
    xz_tol_m: float = 0.05                 # 투영 픽셀에서 다시 읽은 점과 표본점의 수평 차이
    # 골반 지지 영역 (anchor 기준 로컬). 앞뒤는 렌더 seat_contact_band [-0.14, 0.05] 근거, 좌우는 가정
    pelvis_half_width_m: float = 0.15
    pelvis_back_m: float = 0.12
    pelvis_front_m: float = 0.05
    pelvis_from_front_edge_m: float = 0.15
    min_seat_support_fraction: float = 0.9
    # shape 없이 쓰는 발 영역 근사 (anchor 앞쪽). shape 가 있으면 렌더 manifest 의 발 접촉점을 쓴다
    feet_forward_m: tuple = (0.35, 0.55)
    feet_half_width_m: float = 0.15
    feet_sample_radius_m: float = 0.06
    min_floor_fraction: float = 0.9
    obstacle_clearance_m: float = 0.03
    # 지지 접촉 영역: 좌판 범위(p5~p95)에서 수평 seat_rim_margin_m 이내, 높이 [좌판-drop, 좌판+tol] 인 관측 점은
    # 라벨과 무관하게 좌판(윗면·앞 테두리)으로 보고 충돌에서 뺀다. 경계 픽셀은 미분류·옆 물체로 번지기 쉽다
    seat_contact_drop_m: float = 0.10
    seat_rim_margin_m: float = 0.10
    # 화면 잘림: framing.py 공통 정책 (이전 allow_crop / min_visible_vertex_fraction 대체)
    support_height_m: tuple = (0.30, 0.60)  # poses/sit_default.json 에서 덮어씀

    @classmethod
    def from_file(cls, path, pose: dict | None = None) -> "SitPolicy":
        data = json.loads(Path(path).read_text(encoding="utf-8-sig")) if path else {}
        legacy = {"allow_crop", "min_visible_vertex_fraction"} & set(data)
        if legacy:
            raise ValueError(f"정책 키 {sorted(legacy)} 는 공통 화면 판정({FR.POLICY_VERSION})으로 대체됨. 키를 빼세요")
        unknown = set(data) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"알 수 없는 정책 키: {sorted(unknown)}")
        pol = cls(**data)
        if pose is not None:
            pol.pose_id = pose["pose_id"]
            pol.support_height_m = tuple(pose["support_height_m"])
        return pol


@dataclass
class SeatGeometry:
    seat_id: int
    on_object: str | None
    points: np.ndarray       # 관측 좌판 월드 점
    height_m: float
    center: np.ndarray       # Y=좌판 높이
    long_axis: np.ndarray    # 수평 단위벡터
    short_axis: np.ndarray
    long_range: tuple        # center 기준 긴 축 p5..p95
    short_range: tuple
    top_m: float = 0.0       # 관측 좌판 높이 p98 (복원 좌판 기울기 반영)

    def summary(self) -> dict:
        return {"seat_id": self.seat_id, "on_object": self.on_object, "height_m": round(self.height_m, 3),
                "center_world": self.center.round(3).tolist(), "long_axis": self.long_axis.round(4).tolist(),
                "long_extent_m": round(self.long_range[1] - self.long_range[0], 3),
                "short_extent_m": round(self.short_range[1] - self.short_range[0], 3), "points": len(self.points)}


@dataclass
class PoseShapeInfo:
    """렌더 manifest 에서 읽은 포즈 정보 (로컬 좌표)."""
    support_height_m: float
    feet_local: dict
    capsules: dict = field(default_factory=dict)  # name -> (a_local, b_local, radius)
    feet_on_floor: bool | None = None

    @classmethod
    def from_manifest(cls, man: dict) -> "PoseShapeInfo":
        feet = {s: np.array(v["local"], float) for s, v in man["contacts"]["feet"].items()}
        caps = {n: (np.array(c["a_local"]), np.array(c["b_local"]), float(c["radius_m"]))
                for n, c in (man.get("body_collision_proxy") or {}).get("segments", {}).items()}
        legs = (man.get("pose_report") or {}).get("legs", {})
        fof = all(v.get("feet_on_floor", True) for v in legs.values()) if legs else None
        return cls(float(man["support"]["height_m"]), feet, caps, fof)


def seat_geometry(ctx: StandContext, seat_id: int) -> SeatGeometry:
    sc = ctx.scene
    m = (sc.cand_mask == seat_id) & sc.depth_valid
    P = ctx.world[m]
    h = float(np.median(P[:, 1]))
    xz = P[:, [0, 2]]
    c = np.median(xz, 0)
    _, _, vt = np.linalg.svd(xz - c, full_matrices=False)
    e1 = np.array([vt[0, 0], 0.0, vt[0, 1]])
    if e1[0] < 0 or (abs(e1[0]) < 1e-9 and e1[2] < 0):  # 부호 고정 (+X 쪽)
        e1 = -e1
    e2 = np.array([-e1[2], 0.0, e1[0]])
    c3 = np.array([c[0], h, c[1]])
    d = P - c3
    l1, l2 = d @ e1, d @ e2
    return SeatGeometry(seat_id, sc.candidates[seat_id].on_object, P, h, c3, e1, e2,
                        (float(np.percentile(l1, 5)), float(np.percentile(l1, 95))),
                        (float(np.percentile(l2, 5)), float(np.percentile(l2, 95))),
                        float(np.percentile(P[:, 1], 98)))


class SitContext:
    def __init__(self, ctx: StandContext, policy: SitPolicy, pose_info: PoseShapeInfo | None = None):
        self.ctx, self.policy, self.pose_info = ctx, policy, pose_info
        self.shape = ctx.shape

    # ------------------------------------------------------------------
    def _samples_ok(self, pts, accept, y_ref=None, y_tol=None):
        """표본 월드점 → 투영 픽셀이 accept 마스크 안이고 관측 점이 표본과 맞는지. (ok bool[], 관측 Y[])"""
        ctx, pol = self.ctx, self.policy
        w, h = ctx.scene.size
        uv = ctx.project(pts)
        ok = np.zeros(len(pts), bool)
        ys = np.full(len(pts), np.nan)
        for i, ((u, v), p) in enumerate(zip(uv, pts)):
            if not np.all(np.isfinite([u, v])):
                continue
            ui, vi = C.image_to_index(u, v)
            if not (0 <= ui < w and 0 <= vi < h) or not accept[vi, ui] or not ctx.scene.depth_valid[vi, ui]:
                continue
            o = ctx.world[vi, ui]
            if np.hypot(o[0] - p[0], o[2] - p[2]) > pol.xz_tol_m:
                continue
            if y_ref is not None and abs(o[1] - y_ref) > y_tol:
                continue
            ok[i], ys[i] = True, o[1]
        return ok, ys

    def _seat_support(self, seat: SeatGeometry, a, f):
        pol = self.policy
        _, r = horizontal_frame(f)
        lat = np.linspace(-pol.pelvis_half_width_m, pol.pelvis_half_width_m, 5)
        fwd = np.linspace(-pol.pelvis_back_m, pol.pelvis_front_m, 4)
        pts = np.array([a + x * r + z * f for x in lat for z in fwd])
        # 좌석 후보 마스크는 평탄도 필터로 구멍이 생기므로, 같은 물체의 관측 점도 높이가 맞으면 지지로 인정
        sc = self.ctx.scene
        accept = sc.cand_mask == seat.seat_id
        oid = sc.object_id(seat.on_object) if seat.on_object else None
        if oid is not None:
            accept = accept | (sc.objects_mask == oid)
        ok, ys = self._samples_ok(pts, accept, seat.height_m, pol.seat_y_tol_m)
        frac = float(ok.mean())
        return {"status": "approx_pass" if frac >= pol.min_seat_support_fraction else "fail",
                "supported_fraction": round(frac, 3), "samples": len(pts),
                "observed_seat_y_m": round(float(np.nanmedian(ys)), 4) if ok.any() else None,
                "region_local": {"lateral_m": pol.pelvis_half_width_m, "back_m": pol.pelvis_back_m,
                                 "front_m": pol.pelvis_front_m},
                "note": "골반 지지 영역 표본이 같은 좌석 후보 위 관측 점인지. 좌판 강성·쿠션 변형은 미검증"}

    def _feet_floor(self, a, f):
        pol = self.policy
        _, r = horizontal_frame(f)
        if self.pose_info is not None and self.shape is not None:
            centers = [self.shape.to_world(np.array([p[0], 0.0, p[2]]), a, f) * [1, 0, 1]
                       for p in self.pose_info.feet_local.values()]
            src = "render manifest contacts.feet (IK 결과)"
        else:
            mid = sum(pol.feet_forward_m) / 2
            centers = [(a + s * pol.feet_half_width_m * 0.6 * r + mid * f) * [1, 0, 1] for s in (-1, 1)]
            src = f"근사: anchor 앞 {pol.feet_forward_m} m (렌더 전)"
        rr = pol.feet_sample_radius_m
        pts = np.array([c + dx * r + dz * f for c in centers for dx in (-rr, 0, rr) for dz in (-rr, 0, rr)])
        ok, ys = self._samples_ok(pts, self.ctx.allowed_floor)
        frac = float(ok.mean())
        out = {"status": "approx_pass" if frac >= pol.min_floor_fraction else "fail",
               "supported_fraction": round(frac, 3), "samples": len(pts), "source": src,
               "feet_world_xz": [np.round(c[[0, 2]], 3).tolist() for c in centers]}
        if self.pose_info is not None and self.pose_info.feet_on_floor is False:
            out.update(status="fail", note="렌더 IK 보고: 발이 바닥에 닿지 않음 (좌판이 높음)")
        return out

    def _support_zone(self, seat: SeatGeometry) -> np.ndarray:
        """obstacle_pts 중 좌판 자체(윗면·테두리)로 보는 점. 좌석 후보 픽셀 + 좌판 범위 근처의 좌판 높이 띠."""
        ctx, pol = self.ctx, self.policy
        d = ctx.obstacle_pts - seat.center
        l1, l2, y = d @ seat.long_axis, d @ seat.short_axis, ctx.obstacle_pts[:, 1]
        mg = pol.seat_rim_margin_m
        near = ((l1 > seat.long_range[0] - mg) & (l1 < seat.long_range[1] + mg)
                & (l2 > seat.short_range[0] - mg) & (l2 < seat.short_range[1] + mg)
                & (y > seat.height_m - pol.seat_contact_drop_m) & (y < seat.top_m + pol.seat_y_tol_m))
        return near | (ctx.obstacle_cands == seat.seat_id)

    def _appearance_contact(self, a, f, exclude):
        """관측 높은 점(지지 영역 제외)과 외형 메시 표면(조밀화 표본) 사이 거리 ≤ clearance.
        볼록 껍질 대신 표면 거리를 쓴다: 앉은 자세는 머리카락·다리 사이 빈 공간이 커서 껍질이 가짜 충돌을 만든다."""
        ctx, pol, sh = self.ctx, self.policy, self.shape
        c = pol.obstacle_clearance_m
        vox = c  # 복셀 크기 = clearance, 이웃 1칸 → 표면에서 최대 √3·2c 이내 점이 후보, 정확 거리는 다시 계산
        keys = np.unique(np.floor(sh.samples / vox).astype(np.int64), axis=0)
        enc = lambda k: (k[:, 0] + 4096) * 67108864 + (k[:, 1] + 4096) * 8192 + (k[:, 2] + 4096)  # noqa: E731
        offs = np.array([(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)])
        occupied = np.unique(enc((keys[:, None, :] + offs[None]).reshape(-1, 3)))
        lx, ly, lz = ctx._local(ctx.obstacle_pts, a, f)
        q = np.column_stack([lx, ly, lz])
        lo, hi = sh.vertices.min(0) - 2 * c, sh.vertices.max(0) + 2 * c
        cand = np.flatnonzero(np.all((q > lo) & (q < hi), 1) & ~exclude)
        cand = cand[np.isin(enc(np.floor(q[cand] / vox).astype(np.int64)), occupied)]
        hit = np.zeros(len(q), bool)
        dmin = np.full(len(q), np.inf)
        for chunk in np.array_split(cand, max(1, len(cand) // 256)):
            if len(chunk) == 0:
                continue
            near = sh.samples[np.all(np.abs(sh.samples[None] - q[chunk, None]) < 3 * c, 2).any(0)]
            if len(near):
                dmin[chunk] = np.linalg.norm(q[chunk, None] - near[None], axis=2).min(1)
        hit = dmin <= c
        labs = ctx.obstacle_labels
        return {"status": "contact" if hit.any() else "pass", "points_in_envelope": int(hit.sum()),
                "labels_in_envelope": {ctx.scene.object_label(int(i)): int((labs[hit] == i).sum()) for i in np.unique(labs[hit])},
                "hit_local_y_range_m": [round(float(ly[hit].min()), 3), round(float(ly[hit].max()), 3)] if hit.any() else None,
                "clearance_m": c,
                "excluded_support_points": {ctx.scene.object_label(int(i)): int((labs[exclude] == i).sum())
                                            for i in np.unique(labs[exclude])},
                "method": "외형 메시(머리카락·치마 포함) 조밀화 표면까지 거리 vs 관측 높은 점, 지지 영역 제외",
                "note": "몸 충돌은 body_collision(캡슐). 여기 접촉은 경고(APPEARANCE_CONTACT)이며 합성 결과로 확인"}

    def _capsule_collision(self, a, f, exclude):
        """몸 충돌 캡슐(머리카락·치마 제외) vs 관측 높은 점."""
        if self.pose_info is None or not self.pose_info.capsules:
            return {"status": "not_checked", "note": "렌더 manifest body_collision_proxy 없음"}
        ctx = self.ctx
        pts = ctx.obstacle_pts[~exclude]
        labs = ctx.obstacle_labels[~exclude]
        hit = np.zeros(len(pts), bool)
        names = {}
        for name, (pa, pb, rad) in self.pose_info.capsules.items():
            A, B = self.shape.to_world(pa, a, f), self.shape.to_world(pb, a, f)
            ab = B - A
            t = np.clip(((pts - A) @ ab) / max(ab @ ab, 1e-12), 0, 1)
            d = np.linalg.norm(pts - (A + t[:, None] * ab), axis=1)
            h = d <= rad
            if h.any():
                names[name] = int(h.sum())
            hit |= h
        return {"status": "fail" if hit.any() else "pass_observed_points", "points": int(hit.sum()),
                "segments_hit": names,
                "labels": {ctx.scene.object_label(int(i)): int((labs[hit] == i).sum()) for i in np.unique(labs[hit])},
                "method": "렌더 manifest 몸 캡슐 14개 (머리카락·치마·소매 제외) vs 관측 점 (지지면 제외)"}

    # ------------------------------------------------------------------
    def evaluate(self, seat: SeatGeometry, cid: str, a, f, ref: dict) -> dict:
        ctx, pol = self.ctx, self.policy
        res = {"id": cid, "action": "sit", "anchor_ref": ref, "checks": {}, "reasons": [], "warnings": []}
        chk = res["checks"]

        def fail(code):
            res["reasons"].append(code)

        lo, hi = pol.support_height_m
        chk["seat_height"] = {"status": "pass" if lo <= seat.height_m <= hi else "fail",
                              "height_m": round(seat.height_m, 3), "pose_range_m": [lo, hi]}
        if chk["seat_height"]["status"] == "fail":
            fail("SUPPORT_OUT_OF_RANGE")
        chk["seat_support"] = sup = self._seat_support(seat, a, f)
        if sup["status"] == "fail":
            fail("INSUFFICIENT_SEAT_SUPPORT")
        if sup["observed_seat_y_m"] is not None:
            a = np.array([a[0], sup["observed_seat_y_m"], a[2]])
        res["anchor_world_m"] = a.round(4).tolist()
        res["facing_direction_world"] = f.round(4).tolist()
        uv = ctx.project(a)
        res["anchor_image_coord"] = uv.round(2).tolist() if np.all(np.isfinite(uv)) else None
        cam_dir = ctx.cam_pos - a
        res["facing_camera_dot"] = round(float(f @ (cam_dir * [1, 0, 1]) / (np.linalg.norm(cam_dir * [1, 0, 1]) + 1e-9)), 3)
        chk["feet_floor"] = feet = self._feet_floor(a, f)
        if feet["status"] == "fail":
            fail("FEET_NOT_ON_OBSERVED_FLOOR")

        if self.shape is None:
            for k in ("framing_mesh", "observed_obstacles", "body_collision", "visibility", "unobserved_collision"):
                chk[k] = {"status": "not_checked", "note": "--shape 없음 (렌더 메시 필요)"}
            return self._finish(res)

        exclude = self._support_zone(seat)
        chk["body_collision"] = body = self._capsule_collision(a, f, exclude)
        if body["status"] == "fail":
            fail("BODY_COLLISION")
        chk["observed_obstacles"] = obs = self._appearance_contact(a, f, exclude)
        if obs["points_in_envelope"]:
            # 몸은 캡슐로 판정. 외형(머리카락·치마) 접촉은 물리 없는 2차 요소라 경고로 남기고 합성으로 확인
            res["warnings"].append("APPEARANCE_CONTACT")
        chk["framing_mesh"] = fm = ctx._framing_mesh(a, f)
        # 공통 화면 판정. sit_default 는 손짓이 없어 핵심 부위 = 얼굴·몸통. 렌더 manifest 캡슐이 있으면 끝점으로 잘림 확인
        segs = ({n: {"a_world": self.shape.to_world(pa, a, f).tolist(), "b_world": self.shape.to_world(pb, a, f).tolist()}
                 for n, (pa, pb, _) in self.pose_info.capsules.items()} if self.pose_info and self.pose_info.capsules
                else None)
        parts = FR.capsule_part_states(segs, ctx.scene, list(FR.CORE_PARTS)) if fm.get("status") != "in_frame" else None
        chk["framing_policy"] = fp = FR.from_mesh(fm, [], parts, stage="predicted_pose_mesh (sit render shape)")
        if fp["verdict"] == "fail":
            fail("OUT_OF_FRAME")
        elif fp["verdict"] == "unknown":
            res.setdefault("unknown", []).append("FRAMING_UNKNOWN")
        chk["visibility"] = vis = ctx._visibility(a, f)
        fr = vis["fractions"]
        unknown = fr["off_image"] + fr["no_depth"]
        chk["unobserved_collision"] = {
            "status": "unknown" if unknown > 0 else ("accepted_occluded" if fr["hidden"] > 0 else "pass"),
            "hidden_vertex_fraction": fr["hidden"], "unknown_vertex_fraction": round(unknown, 4),
            "policy": "hidden_space_collision_accepted (가려진 부분은 합성에서 보이지 않음)"}
        chk["screen"] = ctx._screen_stats(a, f, fm) if "bbox_px" in fm else {}
        if self.pose_info is not None and abs(self.pose_info.support_height_m - a[1]) > 0.02:
            res["warnings"].append(f"SHAPE_SEAT_HEIGHT_DIFF {self.pose_info.support_height_m:.3f} vs {a[1]:.3f}")
        return self._finish(res)

    def _finish(self, res):
        res["reasons"] = sorted(set(res["reasons"]))
        res["unknown"] = sorted(set(res.get("unknown", [])))
        res["status"] = "rejected" if res["reasons"] else ("unknown" if res["unknown"] else "eligible")
        if "anchor_world_m" in res:
            res["render_placement"] = {
                "coordinate_frame": "geometry_world", "unit": "m", "action": "sit", "pose_id": self.policy.pose_id,
                "anchor_type": "pelvis_seat_contact", "anchor_position": res["anchor_world_m"],
                "facing_rule": "world_direction", "facing_direction": res["facing_direction_world"],
                "support_candidate_id": int(res["anchor_ref"]["seat_id"])}
        return res


def sit_candidates(sctx: SitContext, seat_ids=None) -> tuple[list[dict], list[dict]]:
    """반환: (후보 목록, 좌석 기하 요약). 같은 입력이면 ID·순서가 같다."""
    ctx, pol = sctx.ctx, sctx.policy
    seats = [i for i, c in sorted(ctx.scene.candidates.items()) if c.kind == "seat"]
    if seat_ids is not None:
        seats = [i for i in seats if i in seat_ids]
    out, geo = [], []
    for sid in seats:
        seat = seat_geometry(ctx, sid)
        geo.append(seat.summary())
        lo1, hi1 = seat.long_range
        ks = range(int(np.ceil((lo1 + pol.pelvis_half_width_m) / pol.step_m)),
                   int(np.floor((hi1 - pol.pelvis_half_width_m) / pol.step_m)) + 1)
        for sign, tag in ((1, "p"), (-1, "n")):
            f = sign * seat.short_axis
            front = seat.short_range[1] if sign > 0 else -seat.short_range[0]
            across = front - pol.pelvis_from_front_edge_m
            for k in ks:
                a = seat.center + across * f + k * pol.step_m * seat.long_axis
                cid = f"sit_s{sid}_{tag}_{k * int(round(pol.step_m * 100)):+04d}"
                ref = {"kind": "seat_grid", "rule": pol.version, "seat_id": sid, "facing_side": tag,
                       "long_offset_m": round(k * pol.step_m, 3), "across_offset_m": round(across, 3)}
                out.append(sctx.evaluate(seat, cid, a, f, ref))
    return out, geo


SIT_RANK_VERSION = "sit_rank_v0.2"


def rank_key(c: dict, image_width: int):
    ch = c["checks"]
    fm = ch.get("framing_mesh", {})
    vis = ch.get("visibility", {}).get("fractions", {})
    u = (c.get("anchor_image_coord") or [image_width / 2])[0]
    return (FR.tier_rank(ch.get("framing_policy")) if ch.get("framing_policy") else 9,
            -round(fm.get("visible_vertex_fraction", 1.0), 2),
            round(vis.get("hidden", 0.0) * 20) / 20,
            -round(min(ch["observed_obstacles"].get("nearest_obstacle_gap_m", 0.0) if "nearest_obstacle_gap_m"
                       in ch["observed_obstacles"] else 0.0, 0.3), 2),
            -round(c.get("facing_camera_dot", 0.0), 1),
            round(abs(u - image_width / 2)),
            c["id"])


def rank(eligible: list[dict], image_width: int) -> list[dict]:
    bad = [c["id"] for c in eligible if c["status"] != "eligible"]
    if bad:
        raise ValueError(f"rejected 후보는 순위에 넣을 수 없음: {bad}")
    return sorted(eligible, key=lambda c: rank_key(c, image_width))


def summarize(c: dict) -> str:
    """Jev 요약. 좌표·후보 ID 미포함."""
    ch = c["checks"]
    fm = ch.get("framing_mesh", {})
    parts = [f"seated on {ch['seat_height'].get('height_m', '?')} m seat"]
    d = c.get("facing_camera_dot", 0)
    parts.append("body faces the camera" if d > 0.7 else "body turned partly sideways to the camera" if d > 0.2
                 else "body faces sideways" if d > -0.2 else "body faces away from the camera")
    scr = ch.get("screen", {})
    if "anchor_u_bin" in scr:
        parts.append(f"screen position: {scr['anchor_u_bin']}")
    if fm.get("status") not in (None, "not_checked"):
        parts.append(f"framing (exact mesh): {fm['status'].replace('_', ' ')}")
        if "margins_px" in fm:
            m = fm["margins_px"]
            parts.append(f"margin to image edges px: left {m['left']:.0f}, right {m['right']:.0f}, "
                         f"top {m['top']:.0f}, bottom {m['bottom']:.0f}")
        if "visible_vertex_fraction" in fm:
            parts.append(f"visible inside image {fm['visible_vertex_fraction'] * 100:.0f}%, "
                         f"head {fm['head_visible_fraction'] * 100:.0f}%")
    vis = ch.get("visibility", {})
    if "fractions" in vis:
        parts.append(f"hidden behind nearer real objects {vis['fractions']['hidden'] * 100:.0f}%")
    ov = scr.get("box_overlap_2d")
    if ov:
        parts.append("2D overlap of character bbox with " + ", ".join(f"{k} {v * 100:.0f}%" for k, v in ov.items()))
    o = ch.get("observed_obstacles", {})
    if "nearest_obstacle_gap_m" in o:
        parts.append(f"gap to nearest obstacle (seat excluded) {o['nearest_obstacle_gap_m']:.2f} m")
    return "; ".join(parts)


SIT_INSTRUCTIONS = ("Pick the seated position with the best photo composition for a character sitting on the seat: "
                    "prefer the whole character visible, the face and front of the body readable from the camera, "
                    "less covering of the main objects, and comfortable margins to the image edges. Use only the "
                    "information given; unknown items are unknown, not safe.")


def policy_dict(p: SitPolicy) -> dict:
    return asdict(p)
