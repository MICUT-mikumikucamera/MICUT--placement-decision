"""포즈 후보 → IK 가 렌더할 포즈 출처 결정, render_input/ 쓰기 (제안 형식, 팀 합의 일부 미확정).

합의된 방향 (2026-11-20 전달):
- IK 는 combo 를 직접 받지 않는다. 배치도 combo 를 변환하지 않는다.
- 포즈 단계가 combo 를 뼈 회전값 파일(작업창 export 항목)로 바꿔 후보에 `pose_ref` 로 붙인다.
- placement.json 에는 `pose_id` 와 같은 깊이에 `pose_ref`(placement.json 기준 상대 경로)를 넣는다.
- 등록 포즈는 원본 combo 해시를 등록 파일에 남기고, 배치는 해시가 같을 때만 그 pose_id 를 쓴다.

아직 확인되지 않은 것 (그래서 아래 이름·위치는 제안이며, 맞지 않으면 미지원으로 처리한다):
- 포즈 후보 안의 필드 이름과 위치: `pose_ref`(파일 경로), `pose_id`(새 포즈 ID). 포즈 쪽 people.json 의
  `pose_ref` 는 인물 관측 파일을 가리키는 다른 의미이므로 후보 쪽 이름은 확인이 필요하다.
- 후보의 `pose_ref` 기준 폴더: pose_candidates.json 이 있는 폴더로 가정(제안).
- 등록 파일의 해시 필드: `source.combo_sha256` + `source.combo_hash_rule` (제안, combo_hash.RULE).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import combo_hash as CH

ROOT = Path(__file__).resolve().parents[1]
CHECKER = Path(__file__).with_name("check_render_input.mjs")
CONTRACT = "micut.pose_source/0.1 (proposal, not agreed)"
CAND_POSE_REF = "pose_ref"   # 포즈 후보 필드 (제안)
CAND_POSE_ID = "pose_id"     # 포즈 후보 필드 (제안)
REG_HASH = "combo_sha256"    # 등록 파일 source.<필드> (제안)
REG_RULE = "combo_hash_rule"
POSE_REF_BASE = "pose_candidates.json 이 있는 폴더 (제안)"
POSE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")  # web/preset_pose.js POSE_ID 와 같은 규칙
MAX_POSE_REF_BYTES = 8 << 20                        # tools/pose_ref.mjs 와 같은 한도
RUNTIME_DIR = "poses_runtime"


def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def run_checker(args: list[str], timeout: float = 120) -> dict:
    node = shutil.which("node")
    if node is None:
        return {"ok": False, "code": "NODE_UNAVAILABLE", "error": "node 실행 파일 없음 — IK 입력 검사를 할 수 없음"}
    try:
        r = subprocess.run([node, str(CHECKER), *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": "CHECK_TIMEOUT", "error": f"IK 입력 검사가 {timeout}s 안에 끝나지 않음"}
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    if r.returncode != 0 or not lines:
        return {"ok": False, "code": "CHECK_FAILED", "error": (r.stderr or r.stdout).strip()[-800:]}
    return json.loads(lines[-1])


def registry_models(registry: dict) -> set[str]:
    return {(p.get("source") or {}).get("model_sha256") for p in registry.values()} - {None}


def resolve_ref_path(ref, base_dir: Path):
    """tools/pose_ref.mjs 와 같은 경로 규칙: 상대 경로, 기준 폴더 안, .json, 8 MB 이하."""
    if not isinstance(ref, str) or not ref:
        return None, "POSE_REF_INVALID"
    if os.path.isabs(ref) or re.match(r"^[A-Za-z]:", ref) or ref.startswith(("/", "\\")):
        return None, "POSE_REF_NOT_RELATIVE"
    base = base_dir.resolve()
    f = (base / ref).resolve()
    rel = os.path.relpath(f, base)
    if rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel):
        return None, "POSE_REF_OUTSIDE_BASE"
    if f.suffix.lower() != ".json":
        return None, "POSE_REF_NOT_JSON"
    if not f.is_file():
        return None, "POSE_REF_FILE_NOT_FOUND"
    if f.stat().st_size > MAX_POSE_REF_BYTES:
        return None, "POSE_REF_TOO_LARGE"
    return f, None


def _seat_ranges(cl: dict, ik_range) -> tuple[dict, list[str]]:
    req = cl.get("seat_height_m")
    if cl["action"] != "sit":
        return None, []
    info = {"pose_candidate_requires": req, "ik_accepts": list(ik_range) if ik_range else None, "used": None,
            "mismatch": None, "note": "두 범위의 교집합만 사용. 어느 한쪽을 계약값으로 정하지 않음"}
    if not ik_range:
        return info, ["IK_SEAT_RANGE_UNKNOWN"]
    lo, hi = max(req[0], ik_range[0]), min(req[1], ik_range[1])
    info["mismatch"] = [float(req[0]), float(req[1])] != [float(ik_range[0]), float(ik_range[1])]
    if lo > hi:
        return info, ["SEAT_RANGE_NO_OVERLAP"]
    info["used"] = [float(lo), float(hi)]
    return info, []


def resolve_sources(pose_doc: dict, pose_path: Path, classes: list[dict], registry: dict, registry_dir: Path) -> dict:
    """후보마다 포즈 출처를 정한다. 반환: {candidate_id: info}. info["status"] 는 ready / unsupported."""
    cands = {c.get("candidate_id"): c for c in pose_doc["candidates"]}
    base_dir = Path(pose_path).resolve().parent
    models = registry_models(registry)
    out, node_jobs = {}, {}
    for cl in classes:
        if cl["status"] != "supported":
            continue
        cid, c = cl["candidate_id"], cands[cl["candidate_id"]]
        info = {"contract": CONTRACT, "kind": None, "status": None, "pose_id": None, "reasons": []}
        try:
            info["candidate_combo_sha256"] = CH.combo_sha256(c["combo"])
        except CH.CanonError as e:
            info["candidate_combo_sha256"], info["canon_error"] = None, str(e)
        info["combo_hash_rule"] = CH.RULE
        r = info["reasons"]
        if c.get(CAND_POSE_REF) is not None:
            info.update(kind="pose_ref", requested_pose_ref=c[CAND_POSE_REF], pose_ref_base=POSE_REF_BASE)
            f, why = resolve_ref_path(c[CAND_POSE_REF], base_dir)
            if why:
                r.append(why)
            pid = c.get(CAND_POSE_ID)
            if pid is None:
                r.append("POSE_REF_WITHOUT_POSE_ID")  # pose_id 를 candidate_id 등으로 만들지 않는다
            elif not isinstance(pid, str) or not POSE_ID_RE.match(pid):
                r.append("INVALID_POSE_ID")
            elif pid in registry:
                r.append("POSE_ID_IS_REGISTERED")
            if f is not None:
                info["source_file"], info["source_sha256"] = str(f), sha256_file(f)
                try:
                    entry = json.loads(f.read_text(encoding="utf-8-sig"))
                    ref_base = ((entry.get("combo") or {}).get("base") or {}).get("id")
                    info["pose_ref_combo_base"] = ref_base
                    if ref_base != (c["combo"].get("base") or {}).get("id"):
                        r.append("POSE_REF_BASE_MISMATCH")
                except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
                    r.append("POSE_REF_INVALID_JSON")
            if not r:
                info["pose_id"] = pid
                node_jobs[cid] = str(f)
        elif c.get("combo_ref"):
            ref = c["combo_ref"]
            reg = registry.get(ref)
            info.update(kind="registered", combo_ref=ref)
            if reg is None:
                r.append("NO_REGISTERED_POSE")
            else:
                src = reg.get("source") or {}
                info["registry_combo_sha256"] = src.get(REG_HASH)
                info["registry_preset_version"] = src.get("preset_version")
                if not src.get(REG_HASH):
                    r.append("REGISTRY_COMBO_HASH_MISSING")
                elif src.get(REG_RULE) != CH.RULE:
                    r.append("REGISTRY_COMBO_HASH_RULE_MISMATCH")
                elif info["candidate_combo_sha256"] != src[REG_HASH]:
                    r.append("COMBO_HASH_MISMATCH")
                if reg.get("action") != cl["action"] or reg.get("anchor_type") != cl["anchor_type"]:
                    r.append("REGISTERED_POSE_CONTRACT_MISMATCH")
                if not r:
                    info["pose_id"] = ref
                    info["ik_seat_range"] = reg.get("support_height_m")
        else:
            info["kind"] = None
            r.append("NO_POSE_SOURCE")
        out[cid] = info
    if node_jobs:
        res = run_checker(["poses", str(registry_dir), *node_jobs.values()])
        by_file = {x["file"]: x for x in res.get("results", [])}
        for cid, f in node_jobs.items():
            info, cl = out[cid], next(x for x in classes if x["candidate_id"] == cid)
            x = by_file.get(f)
            if x is None:
                info["reasons"].append("POSE_REF_NOT_VALIDATED")
                info["ik_check"] = {k: res.get(k) for k in ("code", "error")}
                continue
            info["ik_check"] = {"validator": "web/preset_pose.js presetFromWorkshop", **x}
            if not x.get("ok"):
                info["reasons"].append("POSE_REF_REJECTED_BY_IK")
                continue
            if x["action"] != cl["action"] or x["anchor_type"] != cl["anchor_type"]:
                info["reasons"].append("POSE_REF_ACTION_MISMATCH")
            if x.get("model_sha256") not in models:
                info["reasons"].append("POSE_REF_MODEL_MISMATCH")
            info["ik_seat_range"] = x.get("support_height_m")
    for cid, info in out.items():
        cl = next(x for x in classes if x["candidate_id"] == cid)
        if not info["reasons"] and cl["action"] == "sit":
            info["seat_height_ranges"], extra = _seat_ranges(cl, info.get("ik_seat_range"))
            info["reasons"] += extra
        info["reasons"] = sorted(set(info["reasons"]))
        info["status"] = "unsupported" if info["reasons"] else "ready"
        if info["reasons"]:
            info["pose_id"] = None
    return out


def apply_sources(classes: list[dict], sources: dict) -> None:
    """출처가 없는 후보는 미지원으로 바꾼다(다른 포즈로 대체하지 않음). 착석은 사용할 좌판 범위를 교집합으로."""
    for cl in classes:
        info = sources.get(cl["candidate_id"])
        if info is None:
            continue
        cl["pose_source"] = info
        if info["status"] != "ready":
            cl["reasons"] = sorted(set(cl["reasons"]) | set(info["reasons"]))
            cl["status"] = "unsupported"
            cl["action_if_renderable"] = cl["action"]
            cl["action"] = cl["anchor_type"] = None
        elif cl["action"] == "sit":
            cl["seat_height_m_requested"] = cl["seat_height_m"]
            cl["seat_height_m"] = info["seat_height_ranges"]["used"]


def render_request_doc(chosen: dict, placement: dict, facing_rule: str) -> dict:
    """render_input/placement.json 내용. pose_ref·preserve 는 원본 후보 값을 그대로 쓴다."""
    info, pc = chosen["class"]["pose_source"], chosen["pose"]
    doc = {"coordinate_frame": "geometry_world", "unit": "m", "action": placement["action"],
           "pose_id": info["pose_id"], "anchor_type": placement["anchor_type"],
           "anchor_position": placement["anchor_position"], "facing_rule": facing_rule}
    if facing_rule == "world_direction":
        doc["facing_direction"] = placement["facing_direction"]
    doc["support_candidate_id"] = placement["support_candidate_id"]
    doc["selection"] = placement["selection"]
    if info["kind"] == "pose_ref":
        doc["pose_ref"] = f"{RUNTIME_DIR}/{Path(info['source_file']).name}"
    if "preserve" in pc:
        doc["preserve"] = copy.deepcopy(pc["preserve"])
    return doc


def write_render_input(out: Path, input_dir: Path, doc: dict, info: dict, registry_dir: Path) -> dict:
    """render_input/ 를 쓰고 IK 의 렌더 전 검사(경로 해석 포함)를 그 위치에서 실행한다. 실패 시 지운다."""
    ri = out / "render_input"
    ri.mkdir(parents=True, exist_ok=True)
    written = {}
    shutil.copyfile(input_dir / "spatial_info.json", ri / "spatial_info.json")
    written["spatial_info.json"] = sha256_file(ri / "spatial_info.json")
    # IK 렌더러는 사진 물체 관통 검사용 파일을 spatial_info.json 옆에서 찾는다 (tools/render_vrm.mjs sceneFiles).
    # 원본 바이트 그대로 복사하고, 없으면 그 검사가 빠진다고 기록한다.
    scene_files, missing = {}, []
    for name in scene_file_names(input_dir):
        src = input_dir / name
        if src.is_file():
            shutil.copyfile(src, ri / name)
            scene_files[name] = sha256_file(ri / name)
            if scene_files[name] != sha256_file(src):
                missing.append(f"{name} (copy differs)")
        else:
            missing.append(name)
    written.update(scene_files)
    if "pose_ref" in doc:
        dest = ri / doc["pose_ref"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(info["source_file"], dest)
        written[doc["pose_ref"]] = sha256_file(dest)
    (ri / "placement.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    written["placement.json"] = sha256_file(ri / "placement.json")
    check = run_checker(["placement", str(ri / "placement.json"), str(registry_dir)])
    problems = []
    if not check.get("ok"):
        problems.append("IK_INPUT_CHECK_FAILED")
    else:
        if check.get("pose_id") != doc["pose_id"]:
            problems.append("IK_POSE_ID_DIFFERS")
        if "pose_ref" in doc and check.get("pose_ref_sha256") != info.get("source_sha256"):
            problems.append("POSE_REF_COPY_DIFFERS")
    if problems:
        remove_render_input(out)
        written = {}
    return {"status": "fail" if problems else "pass", "problems": problems, "ik_input_check": check,
            "files_sha256": written, "render_status": "not_run_by_placement",
            "scene_files": {"copied_same_bytes": sorted(scene_files), "missing": missing,
                            "note": ("렌더러 사진 물체 관통 검사(penetration_scene)용. 빠진 파일이 있으면 그 검사는 "
                                     "렌더러에서 계산되지 않음")}}


SCENE_FILES = ("depth.npy", "masks.png")


def scene_file_names(input_dir: Path) -> list[str]:
    try:
        info = json.loads((input_dir / "spatial_info.json").read_text(encoding="utf-8-sig"))
        validity = (info.get("depth_validity") or {}).get("file") or "depth_validity.png"
    except (OSError, json.JSONDecodeError):
        validity = "depth_validity.png"
    return [*SCENE_FILES, validity]


def remove_render_input(out: Path) -> list[str]:
    ri = out / "render_input"
    removed = []
    names = {"placement.json", "spatial_info.json", *SCENE_FILES, "depth_validity.png"}
    if (ri / "spatial_info.json").is_file():
        names.update(scene_file_names(ri))
    for name in sorted(names):
        if (ri / name).exists():
            (ri / name).unlink()
            removed.append(str(ri / name))
    if (ri / RUNTIME_DIR).is_dir():
        shutil.rmtree(ri / RUNTIME_DIR)
        removed.append(str(ri / RUNTIME_DIR))
    return removed
