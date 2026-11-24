"""렌더 입력과 결정·진단 출력.

render_input/placement.json 은 IK·렌더 협의 최소 계약 필드만 담는다 (진단·경로 없음).
render_input/spatial_info.json 은 배치에 사용한 사진의 원본 파일을 바이트 그대로 복사한다.
decision.json 은 제안 스키마(micut.stand_decision/0.1, 미확정)다.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

from micut_inspect.scene import Scene

from .manifest import StandModel

ROOT = Path(__file__).resolve().parents[1]
DECISION_SCHEMA = "micut.stand_decision/0.1 (proposal, not agreed)"


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def input_identity(scene: Scene, model: StandModel) -> dict:
    d = scene.input_dir
    files = {"image": scene.image_path, "depth.npy": d / "depth.npy", "masks.png": d / "masks.png",
             "candidates.png": d / "candidates.png", "spatial_info.json": d / "spatial_info.json"}
    return {"input_dir": str(d), "files": {k: {"path": str(p), "sha256": sha256(p)} for k, p in files.items()},
            "model_manifest": {"path": str(model.path), "sha256": model.sha256, "model_id": model.model_id},
            "depth": {"calibrated": scene.info["depth"].get("calibrated"),
                      "calibration": scene.info["depth"].get("calibration"), "rescaled_here": False}}


def render_placement(candidate: dict) -> dict:
    if "render_placement" in candidate:  # 착석 등 후보가 직접 만든 계약 입력
        return candidate["render_placement"]
    a = candidate["anchor_world_m"]
    if abs(a[1]) > 1e-9:
        raise ValueError("서기 anchor 는 Y=0 이어야 함")
    return {"coordinate_frame": "geometry_world", "unit": "m", "anchor_type": "feet_center_on_ground",
            "anchor_position": [float(a[0]), 0.0, float(a[2])], "action": "stand",
            "pose_id": "stand_default", "facing_rule": "look_at_camera"}


def contract_check(placement: dict, spatial_path: Path) -> dict:
    """팀 IK 계약 모듈(ik/contracts.py)로 렌더 측과 같은 검증을 수행한다."""
    sys.path.insert(0, str(ROOT))
    try:
        from micut_ik.contracts import Placement, camera_contract
        Placement.parse(placement)
        camera_contract(json.loads(spatial_path.read_text(encoding="utf-8-sig")))
        return {"status": "pass", "validator": "micut_ik.contracts.Placement.parse + camera_contract"}
    except ImportError as e:
        return {"status": "not_checked", "detail": f"micut_ik.contracts import 실패: {e}"}
    except Exception as e:
        return {"status": "fail", "detail": f"{type(e).__name__}: {e}"}


def write_outputs(out: Path, scene: Scene, model: StandModel, decision: dict, candidates: list[dict]) -> dict:
    """decision 에 선택 후보가 있으면 render_input/ 를 쓴다. 쓴 파일 목록을 반환."""
    out.mkdir(parents=True, exist_ok=True)
    written = {}
    ri = out / "render_input"
    for stale in ("placement.json", "spatial_info.json"):
        (ri / stale).unlink(missing_ok=True)  # 이전 실행의 렌더 입력이 남아 오해를 만들지 않게
    cand = decision.get("selection", {}).get("candidate")
    if decision["selection"]["status"] in ("selected", "exported_for_connection_test") and cand:
        ri.mkdir(parents=True, exist_ok=True)
        placement = render_placement(cand)
        src = scene.input_dir / "spatial_info.json"
        shutil.copyfile(src, ri / "spatial_info.json")
        (ri / "placement.json").write_text(json.dumps(placement, indent=2), encoding="utf-8")
        decision["render_input"] = {"placement": placement,
                                    "spatial_info_sha256": sha256(ri / "spatial_info.json"),
                                    "contract_check": contract_check(placement, ri / "spatial_info.json"),
                                    "render_status": "not_run_by_placement"}
        written["placement"] = ri / "placement.json"
        written["spatial_info"] = ri / "spatial_info.json"
    (out / "decision.json").write_text(json.dumps(decision, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "candidates.json").write_text(json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8")
    written["decision"] = out / "decision.json"
    written["candidates"] = out / "candidates.json"
    return written


def load_render_report(path: Path) -> dict:
    """Blender placement_report.json 또는 VRM vrm_render_report.json 의 projection 부분."""
    r = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    proj = r.get("projection")
    if not isinstance(proj, dict) or "fully_in_frame" not in proj:
        raise ValueError(f"{path}: projection.fully_in_frame 없음")
    # 같은 렌더의 model_manifest.json (몸 캡슐: 부위 잘림 판정용). 없으면 부위 판정은 unknown 이 된다.
    man_f = Path(path).with_name("model_manifest.json")
    manifest = json.loads(man_f.read_text(encoding="utf-8-sig")) if man_f.is_file() else None
    return {"path": str(path), "status": r.get("status"), "fully_in_frame": bool(proj["fully_in_frame"]),
            "bbox_px": proj.get("bbox_px"), "anchor_position": r.get("anchor_position"),
            "facing_direction_geometry": r.get("facing_direction_geometry"),
            "raw": r, "manifest": manifest, "manifest_path": str(man_f) if manifest else None}


def compare_with_render(candidate: dict, report: dict) -> dict:
    """외형 상자 근사와 렌더 정점 bbox 비교. 상자가 렌더 bbox 를 포함해야 근사가 보수적이다."""
    fb = candidate["checks"]["framing_box"]
    out = {"render_fully_in_frame": report["fully_in_frame"], "box_status": fb["status"]}
    rb, bb = report.get("bbox_px"), fb.get("bbox_px")
    if rb and bb:
        tol = 0.5
        out["box_contains_render_bbox"] = all(bb["min"][i] <= rb["min"][i] + tol and rb["max"][i] <= bb["max"][i] + tol
                                              for i in range(2))
        out["render_bbox_px"] = rb
        out["box_bbox_px"] = bb
    contradiction = ((fb["status"] == "guaranteed_in_frame" and not report["fully_in_frame"])
                     or (fb["status"] == "certainly_cropped" and report["fully_in_frame"]))
    out["consistent"] = not contradiction and out.get("box_contains_render_bbox", True)
    ra = report.get("anchor_position")
    if ra is not None:
        out["anchor_matches"] = max(abs(ra[i] - candidate["anchor_world_m"][i]) for i in range(3)) < 1e-3
    return out
