"""(실험) 포즈별 외형 상자 탐색: pose_ref 후보마다 IK(VRM) 렌더를 한 번 돌려 매니페스트의
normalized_local_bounds_m(포즈·IK·머리카락 정리 후 전체 메시를 감싸는 캐릭터 기준 상자)를 모은다.

pose_ref 파일은 뼈 회전값이라 그것만으로 외형이 나오지 않는다. VRM 모델에 포즈를 적용해야 하므로
IK 렌더러(tools/render_vrm.mjs, IK 담당 코드, 수정하지 않음)를 그대로 호출한다. 사진 합성은 하지 않는다.
시선(카메라 쪽 고개 돌림)과 머리카락 정리는 위치에 따라 달라질 수 있어, 탐색 위치를 결과에 남긴다.

  python tools/probe_pose_bounds.py --pose-candidates run/pose_candidates_with_ref.json \
      --geometry-dir data/chair2_v5 --anchor 0.1,0.9 --model model/miku.vrm --out-dir out/probe
  → out/probe/pose_bounds.json (micut.pose_bounds/0.1, 실험)

서기(B01~B04, B13)만 지원한다. 의자 기본 자세는 좌판 기준점이 필요해 아직 탐색하지 않는다(건너뜀으로 기록).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from micut_place import pose_view as PV  # noqa: E402

STAND_BASES = {"B01", "B02", "B03", "B04", "B13"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pose-candidates", required=True, type=Path)
    ap.add_argument("--geometry-dir", required=True, type=Path)
    ap.add_argument("--anchor", required=True, help="탐색 위치 X,Z (geometry_world m, 서기 Y=0)")
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--render-scale", default="0.5", help="외형 상자는 해상도와 무관. 속도용")
    a = ap.parse_args(argv)
    x, z = (float(v) for v in a.anchor.split(","))
    doc = json.loads(a.pose_candidates.read_text(encoding="utf-8"))
    base_dir = a.pose_candidates.resolve().parent
    a.out_dir.mkdir(parents=True, exist_ok=True)
    entries, skipped = {}, []
    for c in doc["candidates"]:
        cid, ref, pid = c.get("candidate_id"), c.get("pose_ref"), c.get("pose_id")
        if not ref or not pid:
            skipped.append({"candidate_id": cid, "reason": "pose_ref 또는 pose_id 없음"})
            continue
        src = (base_dir / ref).resolve()
        data = src.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        entry = json.loads(data.decode("utf-8-sig"))
        base = ((entry.get("combo") or {}).get("base") or {}).get("id")
        if base not in STAND_BASES:
            skipped.append({"candidate_id": cid, "reason": f"base {base}: 서기만 탐색 (착석 탐색 미구현)"})
            continue
        d = a.out_dir / cid
        if d.exists():
            shutil.rmtree(d)
        (d / "poses_runtime").mkdir(parents=True)
        shutil.copyfile(src, d / "poses_runtime" / src.name)
        placement = {"coordinate_frame": "geometry_world", "unit": "m", "action": "stand", "pose_id": pid,
                     "anchor_type": "feet_center_on_ground", "anchor_position": [x, 0.0, z],
                     "facing_rule": "look_at_camera", "pose_ref": f"poses_runtime/{src.name}", "selection": "probe"}
        (d / "placement.json").write_text(json.dumps(placement, indent=2), encoding="utf-8")
        r = subprocess.run(["node", str(ROOT / "tools/render_vrm.mjs"), "--model", str(a.model.resolve()),
                            "--spatial", str((a.geometry_dir / "spatial_info.json").resolve()),
                            "--placement", str(d / "placement.json"), "--out", str(d / "render"),
                            "--render-scale", a.render_scale], cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", timeout=900)
        man_f = d / "render" / "model_manifest.json"
        if r.returncode != 0 or not man_f.is_file():
            skipped.append({"candidate_id": cid, "reason": "probe render failed",
                            "detail": (r.stdout + r.stderr).strip()[-600:]})
            continue
        man = json.loads(man_f.read_text(encoding="utf-8"))
        b = man["normalized_local_bounds_m"]
        rep = json.loads((d / "render" / "placement_report.json").read_text(encoding="utf-8"))
        entries[f"pose_ref_sha256:{sha}"] = {
            "candidate_id": cid, "pose_id": pid, "pose_ref_sha256": sha, "base": base,
            "local_min": b["min"], "local_max": b["max"], "size": b["size"],
            "frame": man.get("local_frame"), "includes": man.get("includes"),
            # 포즈별 검사(micut_place/pose_checks.py)용: 몸 캡슐(로컬), IK 발 접촉점(로컬), 다리 IK 보고
            "capsules": {n: {k: c[k] for k in ("a_local", "b_local", "radius_m")}
                         for n, c in ((man.get("body_collision_proxy") or {}).get("segments") or {}).items()},
            "capsules_excludes": (man.get("body_collision_proxy") or {}).get("excludes"),
            "feet_local": {s: v["local"] for s, v in ((man.get("contacts") or {}).get("feet") or {}).items()} or None,
            "legs": (man.get("pose_report") or {}).get("legs"),
            "airborne": (man.get("pose_report") or {}).get("airborne"),
            "penetration_scene_at_probe": man.get("penetration_scene"),
            "probe": {"anchor_position": [x, 0.0, z], "facing_rule": "look_at_camera",
                      "facing_direction_geometry": man.get("facing_direction_geometry"),
                      "render_status": rep.get("status"), "renderer": rep.get("renderer"),
                      "pose_source": man.get("pose_source"),
                      "note": ("탐색 위치 한 곳의 렌더 결과. 시선 고개 돌림·머리카락 정리는 위치에 따라 달라질 수 있음")}}
        print(f"{cid}: bounds size {[round(v, 3) for v in b['size']]} ({rep.get('status')})")
    out = {"schema": PV.BOUNDS_SCHEMA, "source": "tools/probe_pose_bounds.py", "model_sha256":
           hashlib.sha256(a.model.read_bytes()).hexdigest(), "geometry_dir": str(a.geometry_dir),
           "entries": entries, "skipped": skipped}
    (a.out_dir / "pose_bounds.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {a.out_dir / 'pose_bounds.json'} ({len(entries)} poses, {len(skipped)} skipped)")
    return 0 if entries else 1


if __name__ == "__main__":
    raise SystemExit(main())
