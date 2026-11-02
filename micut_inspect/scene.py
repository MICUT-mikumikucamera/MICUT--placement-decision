"""기하 산출물 로더와 입력 검증.

물체 ID(masks.png)와 후보 ID(candidates.png)는 별개의 namespace 다.
물체는 JSON label 로 찾고, 후보는 candidates.floor.id / candidates.seats[].id 로 찾는다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from .coords import Intrinsics

ORTHO_TOL = 1e-3


class InputError(Exception):
    """계산 결과의 의미가 달라지는 치명적 입력 오류 (INVALID_INPUT / UNSUPPORTED_DEPTH)."""

    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code


@dataclass
class Issue:
    level: str  # "warning" | "info"
    code: str
    message: str


@dataclass
class Candidate:
    id: int
    kind: str  # "floor" | "seat"
    on_object: str | None
    meta: dict


@dataclass
class Scene:
    input_dir: Path
    image_path: Path
    image: np.ndarray            # (H, W, 3) uint8
    depth: np.ndarray            # (H, W) float32, m, 카메라 z
    depth_mm: np.ndarray | None  # (H, W) uint16 원본 그대로
    depth_valid: np.ndarray      # (H, W) bool
    objects_mask: np.ndarray     # (H, W) uint8, 값 = 물체 ID
    cand_mask: np.ndarray        # (H, W) uint8, 값 = 후보 ID
    info: dict
    K: Intrinsics
    R: np.ndarray
    t: np.ndarray
    objects: dict[int, dict]          # 물체 ID → JSON object
    candidates: dict[int, Candidate]  # 후보 ID → Candidate
    issues: list[Issue] = field(default_factory=list)

    @property
    def size(self) -> tuple[int, int]:
        h, w = self.depth.shape
        return w, h

    def object_label(self, obj_id: int) -> str:
        if obj_id == 0:
            return "unclassified"
        o = self.objects.get(obj_id)
        return o["label"] if o else f"unknown#{obj_id}"

    def object_id(self, label: str) -> int | None:
        ids = [i for i, o in self.objects.items() if o["label"] == label]
        return ids[0] if len(ids) == 1 else None

    def candidate_label(self, cand_id: int) -> str:
        if cand_id == 0:
            return "none"
        c = self.candidates.get(cand_id)
        if c is None:
            return f"unknown#{cand_id}"
        return "floor" if c.kind == "floor" else f"seat on {c.on_object}"


def _load_gray(path: Path, expect_dtype) -> np.ndarray:
    with Image.open(path) as im:
        a = np.array(im)
    if a.ndim != 2:
        raise InputError("INVALID_INPUT", f"{path.name}: 단일 채널이어야 함 (shape={a.shape}, mode={im.mode})")
    if a.dtype != expect_dtype:
        raise InputError("INVALID_INPUT", f"{path.name}: dtype {a.dtype}, 기대값 {np.dtype(expect_dtype)}")
    return a


def _require(d: dict, path: str):
    cur = d
    for key in path.split("."):
        if not isinstance(cur, dict) or key not in cur:
            raise InputError("INVALID_INPUT", f"spatial_info.json 에 '{path}' 없음")
        cur = cur[key]
    return cur


def load_scene(input_dir: str | Path, image_path: str | Path | None = None) -> Scene:
    """입력 폴더를 읽고 검증한다. 치명적 오류는 InputError, 나머지는 scene.issues 에 기록."""
    d = Path(input_dir)
    issues: list[Issue] = []

    info = json.loads((d / "spatial_info.json").read_text(encoding="utf-8"))

    # --- 이미지 경로: JSON 의 image.file 과 실제 파일이 다를 수 있다 ---
    json_name = info.get("image", {}).get("file")
    if image_path is not None:
        img_path = Path(image_path)
    elif json_name and (d / json_name).exists():
        img_path = d / json_name
    elif (d / "image.jpg").exists():
        img_path = d / "image.jpg"
        if json_name and json_name != "image.jpg":
            issues.append(Issue("warning", "IMAGE_FILENAME_MISMATCH",
                                f"JSON image.file='{json_name}' 이 없어 image.jpg 사용"))
    else:
        raise InputError("INVALID_INPUT", f"이미지 없음 (JSON image.file={json_name!r}, image.jpg 도 없음)")
    with Image.open(img_path) as im:
        image = np.array(im.convert("RGB")) if im.mode != "RGB" else np.array(im)

    # --- 깊이 ---
    depth = np.load(d / "depth.npy", allow_pickle=False)
    if depth.ndim != 2 or not np.issubdtype(depth.dtype, np.floating):
        raise InputError("INVALID_INPUT", f"depth.npy: 2차원 실수 배열이어야 함 (shape={depth.shape}, dtype={depth.dtype})")
    depth_valid = np.isfinite(depth) & (depth > 0)
    n_bad = int((~depth_valid).sum())
    if n_bad:
        issues.append(Issue("warning", "INVALID_DEPTH_PIXELS", f"유효하지 않은 깊이 {n_bad}px (선택 불가 처리)"))

    dinfo = _require(info, "depth")
    if dinfo.get("kind") != "metric" or dinfo.get("unit") != "m":
        raise InputError("UNSUPPORTED_DEPTH", f"metric/m 깊이만 지원 (kind={dinfo.get('kind')}, unit={dinfo.get('unit')})")
    if not dinfo.get("calibrated", False):
        issues.append(Issue("warning", "DEPTH_UNCALIBRATED", "미보정 metric 깊이: 절대 크기 신뢰도 낮음"))
    else:
        issues.append(Issue("info", "DEPTH_CALIBRATED",
                            f"보정 완료 입력 {dinfo.get('calibration')} — depth_scale 재적용하지 않음"))

    depth_mm = None
    if (d / "depth_mm.png").exists():
        depth_mm = _load_gray(d / "depth_mm.png", np.uint16)

    objects_mask = _load_gray(d / "masks.png", np.uint8)
    cand_mask = _load_gray(d / "candidates.png", np.uint8)

    # --- 해상도 일치 (check.jpg 는 미리보기라 제외) ---
    h, w = depth.shape
    shapes = {"image": image.shape[:2], "masks.png": objects_mask.shape, "candidates.png": cand_mask.shape}
    if depth_mm is not None:
        shapes["depth_mm.png"] = depth_mm.shape
    bad = {k: s for k, s in shapes.items() if s != (h, w)}
    if bad:
        raise InputError("INVALID_INPUT", f"해상도 불일치: depth={(h, w)}, {bad}")
    jw, jh = info.get("image", {}).get("width"), info.get("image", {}).get("height")
    if (jw, jh) != (w, h):
        raise InputError("INVALID_INPUT", f"JSON image 크기 {(jw, jh)} != 배열 크기 {(w, h)} — 내부 파라미터 기준 불일치")

    if depth_mm is not None:
        both = depth_valid & (depth_mm > 0)
        diff = float(np.abs(depth_mm[both] / 1000.0 - depth[both]).max()) if both.any() else float("nan")
        issues.append(Issue("info", "DEPTH_NPY_VS_PNG", f"max |png/1000 - npy| = {diff:.6f} m"))
        if diff > 0.002:
            issues.append(Issue("warning", "DEPTH_NPY_PNG_DIFF", f"NPY 와 PNG 깊이 차이 {diff:.4f} m (> 2mm)"))

    # --- 카메라 / 변환 ---
    cam = _require(info, "camera")
    try:
        K = Intrinsics(float(cam["fx"]), float(cam["fy"]), float(cam["cx"]), float(cam["cy"]))
    except (KeyError, TypeError, ValueError) as e:
        raise InputError("INVALID_INPUT", f"camera 내부 파라미터 누락/오류: {e}")
    if not (K.fx > 0 and K.fy > 0):
        raise InputError("INVALID_INPUT", f"fx/fy 는 양수여야 함: {K}")
    R = np.asarray(_require(info, "ground_plane.cam_to_world.R"), float)
    t = np.asarray(_require(info, "ground_plane.cam_to_world.t"), float)
    if R.shape != (3, 3) or t.shape != (3,):
        raise InputError("INVALID_INPUT", f"cam_to_world 형태 오류 R{R.shape} t{t.shape}")
    ortho_err = float(np.abs(R @ R.T - np.eye(3)).max())
    if ortho_err > ORTHO_TOL:
        raise InputError("INVALID_INPUT", f"R 이 직교 행렬이 아님 (max|RR^T-I|={ortho_err:.2e})")
    det = float(np.linalg.det(R))
    if det < 0:
        issues.append(Issue("info", "R_HAS_REFLECTION",
                            f"det(R)={det:.4f}: 축 반전 포함. 쿼터니언화 금지, 역변환은 R.T"))

    # --- 물체 ---
    objects = {}
    for o in info.get("objects", []):
        objects[int(o["id"])] = o
    labels = [o["label"] for o in objects.values()]
    for lab in set(labels):
        if labels.count(lab) > 1:
            issues.append(Issue("warning", "DUPLICATE_OBJECT_LABEL", f"label '{lab}' 가 여러 ID 에 존재"))
    ids_in_mask, counts = np.unique(objects_mask, return_counts=True)
    actual_area = dict(zip(ids_in_mask.tolist(), counts.tolist()))
    for i in ids_in_mask.tolist():
        if i != 0 and i not in objects:
            issues.append(Issue("warning", "UNKNOWN_OBJECT_ID", f"masks.png 값 {i} 이 objects[] 에 없음"))
    for i, o in objects.items():
        a = actual_area.get(i, 0)
        if o.get("mask_area_px") is not None and a != o["mask_area_px"]:
            issues.append(Issue("warning", "OBJECT_AREA_MISMATCH",
                                f"object {i} ({o['label']}): JSON {o['mask_area_px']}px vs 마스크 {a}px"))

    # --- 후보 ---
    cinfo = _require(info, "candidates")
    candidates: dict[int, Candidate] = {}
    if "floor" in cinfo:
        f = cinfo["floor"]
        candidates[int(f["id"])] = Candidate(int(f["id"]), "floor", None, f)
    for s in cinfo.get("seats", []):
        sid = int(s["id"])
        if sid in candidates:
            raise InputError("INVALID_INPUT", f"후보 ID {sid} 중복")
        candidates[sid] = Candidate(sid, "seat", s.get("on_object"), s)
        if s.get("on_object") and s["on_object"] not in labels:
            issues.append(Issue("warning", "UNKNOWN_ON_OBJECT", f"후보 {sid}.on_object='{s['on_object']}' 에 해당하는 물체 없음"))
    cids, ccounts = np.unique(cand_mask, return_counts=True)
    cand_area = dict(zip(cids.tolist(), ccounts.tolist()))
    for i in cids.tolist():
        if i != 0 and i not in candidates:
            issues.append(Issue("warning", "UNKNOWN_CANDIDATE_ID", f"candidates.png 값 {i} 이 JSON 에 없음"))
    for i, c in candidates.items():
        a = cand_area.get(i, 0)
        if a == 0:
            issues.append(Issue("warning", "EMPTY_CANDIDATE", f"후보 {i} 가 candidates.png 에 없음"))
        elif c.meta.get("pixel_area") is not None and a != c.meta["pixel_area"]:
            issues.append(Issue("warning", "CANDIDATE_AREA_MISMATCH",
                                f"후보 {i}: JSON {c.meta['pixel_area']}px vs 마스크 {a}px"))

    return Scene(d, img_path, image, depth.astype(np.float32, copy=False), depth_mm, depth_valid,
                 objects_mask, cand_mask, info, K, R, t, objects, candidates, issues)
