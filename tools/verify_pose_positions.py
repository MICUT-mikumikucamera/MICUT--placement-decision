"""(실험) 포즈 × 위치 케이스를 실제 VRM 렌더·합성으로 확인하고 비교 시트를 만든다.

배치 결과(`python -m micut_place combo ... --pose-checks` 출력 폴더)와 진단 케이스 파일을 받아, 케이스마다
1) render_input 작성: pose_ref 를 placement.json 옆 poses_runtime/ 로 복사(해시 확인), spatial_info·depth.npy·masks.png·
   depth_validity 원본 바이트 복사, IK 렌더 전 검사 (micut_place/pose_source.write_render_input 그대로)
2) IK 렌더러 실행 (tools/render_vrm.mjs, 수정하지 않음) → 3) 합성 (tools/finalize.py, 수정하지 않음)
4) 렌더 후 검증 (micut_place/render_verify.py) 을 하고, 렌더 전 예측(기준 상자·기준 메시·포즈별)과 나란히 기록한다.
선택을 바꾸지 않는다. 자연스러움은 판정하지 않고 사람 검토용 시트(sheet.png, sheet.html)로 남긴다.

  python tools/verify_pose_positions.py --combo-dir out/mid_chair2/pose_checks --ref-mesh-dir out/mid_chair2/ref_mesh \
      --cases examples/diagnostics/chair2_mid_cases.json --input-dir data/chair2_v5 \
      --manifest data/stand_model_manifest.json --model "model/<file>.vrm" --out out/mid_chair2/renders
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import math
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from micut_inspect.scene import load_scene  # noqa: E402
from micut_place import combo as CB  # noqa: E402
from micut_place import framing as FR  # noqa: E402
from micut_place import pose_checks as PC  # noqa: E402
from micut_place import pose_source as PS  # noqa: E402
from micut_place import render_verify as RV  # noqa: E402
from micut_place.manifest import load_stand_model  # noqa: E402
from micut_place.stand import StandContext, StandPolicy  # noqa: E402

SCHEMA = "micut.pose_position_render_check/0.1 (experiment, not agreed)"


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def run(cmd, log: Path, timeout=900) -> int:
    t = time.time()
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    log.write_text(f"$ {' '.join(map(str, cmd))}\n# exit {r.returncode} in {time.time() - t:.1f}s\n"
                   f"--- stdout\n{r.stdout}\n--- stderr\n{r.stderr}", encoding="utf-8")
    return r.returncode


def ref_status(c: dict | None) -> dict | None:
    if c is None:
        return None
    ch = c["checks"]
    return {"status": c["status"], "reasons": c["reasons"], "unknown": c.get("unknown", []),
            "check_mode": c.get("check_mode"),
            "obstacles": {k: ch.get("observed_obstacles", {}).get(k) for k in ("status", "labels_in_envelope")},
            "support": ch.get("support", {}).get("status"),
            "framing": {k: (ch.get("framing_policy") or {}).get(k) for k in ("stage", "verdict", "reasons")},
            "framing_source_status": ch.get("framing_mesh", ch.get("framing_box", {})).get("status"),
            "visible_vertex_fraction": ch.get("framing_mesh", {}).get("visible_vertex_fraction")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--combo-dir", required=True, type=Path, help="combo --pose-checks 출력 폴더")
    ap.add_argument("--ref-mesh-dir", type=Path, help="같은 입력의 combo --stand-shape 출력 (기준 메시 비교용)")
    ap.add_argument("--cases", required=True, type=Path)
    ap.add_argument("--input-dir", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--pose-registry", type=Path, default=ROOT / "poses")
    ap.add_argument("--render-scale", default="1")
    ap.add_argument("--reuse", action="store_true", help="이미 렌더된 케이스는 다시 렌더하지 않음")
    a = ap.parse_args(argv)

    dec = load(a.combo_dir / "decision.json")
    if "pose_checks" not in dec:
        raise SystemExit("--combo-dir 은 combo --pose-checks 출력이어야 함")
    pose_doc = load(dec["input"]["pose_candidates"]["path"])
    pose_by_id = {c["candidate_id"]: c for c in pose_doc["candidates"]}
    sources = dec["pose_sources"]
    pchecks = load(a.combo_dir / "pose_checks.json")["poses"]
    ref_box = {c["id"]: c for c in load(a.combo_dir / "candidates.json")}
    ref_mesh = {c["id"]: c for c in load(a.ref_mesh_dir / "candidates.json")} if a.ref_mesh_dir else {}
    bounds = load(dec["view"]["pose_bounds_file"])["entries"]
    cases = load(a.cases)
    scene = load_scene(a.input_dir)
    validity = CB.apply_depth_validity(scene)
    model = load_stand_model(a.manifest)
    ctx = StandContext(scene, model, StandPolicy())
    cam = np.asarray(ctx.cam_pos, float)
    if a.out.exists() and not a.reuse:
        shutil.rmtree(a.out)
    a.out.mkdir(parents=True, exist_ok=True)

    rows = []
    for cid in cases["poses"]:
        src, pc = sources[cid], pose_by_id[cid]
        if src.get("status") != "ready":
            rows.append({"pose": cid, "skipped": f"pose source not ready: {src.get('reasons')}"})
            continue
        key_parts = FR.key_parts_from_combo(pc.get("combo"))
        bkey = f"pose_ref_sha256:{src['source_sha256']}"
        probe = PC.PoseProbe.from_entry(bkey, bounds[bkey]) if bkey in bounds else None
        evals = {e["id"]: e for e in pchecks.get(cid, {}).get("evaluations", [])}
        name = (pc.get("combo") or {}).get("meta", {}).get("name") or pc.get("combo_ref")
        for case in cases["cases"]:
            if case.get("poses") and cid not in case["poses"]:
                continue  # 이 케이스는 일부 포즈만 렌더 (렌더 수 제한, 이유는 케이스 note)
            sid = case["spatial_id"]
            sp = ref_box[sid]
            an = sp["anchor_world_m"]
            d = a.out / f"{cid}_{case['label']}"
            row = {"pose": cid, "pose_name": name, "combo_ref": pc.get("combo_ref"), "label": case["label"],
                   "role": case["role"], "spatial_id": sid, "anchor_world_m": an,
                   "camera_distance_m": round(math.hypot(an[0] - cam[0], an[2] - cam[2]), 2), "note": case["note"],
                   "pose_source": {"pose_id": src["pose_id"], "pose_ref": src["requested_pose_ref"],
                                   "source_sha256": src["source_sha256"],
                                   "origin": cases.get("pose_source_origin", "see pose candidates file"),
                                   "conversion": pc.get("conversion"), "ik_supported": pc.get("ik_supported")},
                   "pre_render": {"reference_box": ref_status(sp), "reference_mesh": ref_status(ref_mesh.get(sid)),
                                  "pose_specific": evals.get(sid) or {"status": "rejected_by_position",
                                                                      "reasons": sp["reasons"]}},
                   "scale_assumption": cases.get("scale_note")}
            ri_done = (d / "render" / "placement_report.json").is_file() and a.reuse
            if not ri_done:
                doc = {"coordinate_frame": "geometry_world", "unit": "m", "action": "stand", "pose_id": src["pose_id"],
                       "anchor_type": "feet_center_on_ground", "anchor_position": an, "facing_rule": "look_at_camera",
                       "support_candidate_id": int(ctx.floor_cand_id), "selection": "experiment_render",
                       "pose_ref": f"{PS.RUNTIME_DIR}/{Path(src['source_file']).name}"}
                if "preserve" in pc:
                    doc["preserve"] = pc["preserve"]
                chk = PS.write_render_input(d, a.input_dir, doc, src, a.pose_registry)
                row["render_input_check"] = {k: chk[k] for k in ("status", "problems", "files_sha256", "scene_files")}
                row["render_input_check"]["pose_ref_copy_same_sha256"] = (
                    chk["files_sha256"].get(doc["pose_ref"]) == src["source_sha256"])
                if chk["status"] != "pass":
                    rows.append(row)
                    continue
                ri = d / "render_input"
                rc = run(["node", "tools/render_vrm.mjs", "--model", str(a.model.resolve()), "--spatial",
                          str(ri / "spatial_info.json"), "--placement", str(ri / "placement.json"), "--photo",
                          str((a.input_dir / "image.jpg").resolve()), "--out", str(d / "render"),
                          "--render-scale", a.render_scale], d / "render.log")
                row["render_exit"] = rc
                if rc == 0:
                    row["finalize_exit"] = run(["uv", "run", "--no-project", "--with", "numpy", "--with", "pillow",
                                                "--with", "OpenEXR", "python", "tools/finalize.py", "--render-dir",
                                                str(d / "render"), "--geometry-dir", str(a.input_dir), "--out",
                                                str(d / "final"), "--job-id", f"exp_{cid}_{case['label']}"],
                                               d / "finalize.log")
            else:
                row["render_input_check"] = {"status": "reused"}
            row["post_render"] = RV.verify(d / "render", scene, ctx, key_parts, probe, d / "final" / "result.json")
            row["preserve"] = {"in_candidate": pc.get("preserve"), "passed_to_placement_json":
                               (load(d / "render_input" / "placement.json").get("preserve")
                                if (d / "render_input" / "placement.json").is_file() else None),
                               "ik_applied": "unknown"}
            rows.append(row)
            print(f"{cid} {case['label']:>3} {sid}: pre(pose)={row['pre_render']['pose_specific'].get('status')} "
                  f"post={row['post_render'].get('verdict')} {row['post_render'].get('fails', '')}")
    doc = {"schema": SCHEMA, "inputs": {"combo_dir": str(a.combo_dir), "ref_mesh_dir": str(a.ref_mesh_dir),
                                        "cases": str(a.cases), "input_dir": str(a.input_dir),
                                        "depth_validity": validity, "model": a.model.name},
           "renders": sum(1 for r in rows if r.get("render_exit") is not None),
           "not_rendered": cases.get("not_rendered"), "rows": rows,
           "notes": ["렌더 전 예측(pre_render)과 렌더 후 보고(post_render)는 별개", FR.FRACTION_UNIT,
                     "자연스러움은 수치로 판정하지 않음: sheet.png / sheet.html 로 사람 검토"]}
    (a.out / "results.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    write_sheet(a.out, rows, cases)
    print(f"wrote {a.out / 'results.json'}, sheet.png, sheet.html, sheet.csv")
    return 0


# ---------------------------------------------------------------------------------------------- 비교 시트
def _font(size):
    for f in ("C:/Windows/Fonts/malgun.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(f).is_file():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def _cell_lines(r) -> list[str]:
    pre, post = r["pre_render"], r.get("post_render") or {}
    rb, rm, ps = pre["reference_box"] or {}, pre["reference_mesh"] or {}, pre["pose_specific"] or {}
    fr = post.get("framing") or {}
    ov = (fr.get("overall") or {}).get("value")
    occ = (post.get("occlusion_by_photo_objects") or {}).get("occluded_fraction")
    scp = (post.get("scene_penetration") or {})
    return [f"{r['label']} {r['role']}  {r['camera_distance_m']:.2f} m",
            f"box(ref): {rb.get('status')} {','.join(rb.get('reasons') or [])[:28]}",
            f"mesh(ref): {rm.get('status')} {','.join(rm.get('reasons') or [])[:28]}",
            f"pose: {ps.get('status')} {','.join(ps.get('reasons') or [])[:30]}",
            f"render: {post.get('verdict')} {','.join(post.get('fails') or [])[:30]}",
            f"frame {fr.get('verdict')} {fr.get('tier') or ''} vtx {ov if ov is not None else '-'}",
            f"scene pen {scp.get('status')} {scp.get('by_object') or ''}"[:44],
            f"occluded {occ if occ is not None else '-'}"]


def write_sheet(out: Path, rows: list[dict], cases: dict):
    rows = [r for r in rows if "label" in r]
    labels = [c["label"] for c in cases["cases"]]
    poses = list(dict.fromkeys(r["pose"] for r in rows))
    tw, th, txt = 260, 347, 150
    sheet = Image.new("RGB", (60 + tw * len(labels), 30 + (th + txt) * len(poses)), "white")
    dr = ImageDraw.Draw(sheet)
    f, fb = _font(12), _font(15)
    for j, lab in enumerate(labels):
        dr.text((60 + j * tw + 4, 6), lab, fill="black", font=fb)
    for i, p in enumerate(poses):
        y0 = 30 + i * (th + txt)
        dr.text((4, y0 + 4), p, fill="black", font=fb)
        for j, lab in enumerate(labels):
            r = next((x for x in rows if x["pose"] == p and x["label"] == lab), None)
            if r is None:
                continue
            x0 = 60 + j * tw
            img = out / f"{p}_{lab}" / "final" / "final.jpg"
            if img.is_file():
                with Image.open(img) as im:
                    sheet.paste(im.convert("RGB").resize((tw - 4, th - 4)), (x0 + 2, y0 + 2))
            else:
                dr.rectangle([x0 + 2, y0 + 2, x0 + tw - 2, y0 + th - 2], outline="gray")
                dr.text((x0 + 10, y0 + 20), "not rendered", fill="gray", font=f)
            verdict = (r.get("post_render") or {}).get("verdict")
            col = {"pass_checked": (40, 160, 60), "fail": (200, 40, 40)}.get(verdict, (200, 140, 0))
            dr.rectangle([x0 + 1, y0 + 1, x0 + tw - 1, y0 + th - 1], outline=col, width=3)
            for k, line in enumerate(_cell_lines(r)):
                dr.text((x0 + 4, y0 + th + 2 + k * 17), line, fill="black", font=f)
    sheet.save(out / "sheet.png")
    cols = ["pose", "pose_name", "label", "role", "spatial_id", "camera_distance_m", "ref_box", "ref_mesh",
            "pose_specific", "pose_reasons", "pose_warnings", "render_verdict", "render_fails", "render_unknown",
            "framing_verdict", "framing_tier", "visible_vertex_fraction", "parts_cropped", "scene_penetration",
            "scene_penetration_by_object", "occluded_fraction", "legs_ok", "probe_bounds_diff_m",
            "probe_capsule_diff_m"]
    recs = []
    for r in rows:
        pre, post = r["pre_render"], r.get("post_render") or {}
        fr = post.get("framing") or {}
        legs = (post.get("ik") or {}).get("legs") or {}
        pva = post.get("probe_vs_actual") or {}
        recs.append({
            "pose": r["pose"], "pose_name": r["pose_name"], "label": r["label"], "role": r["role"],
            "spatial_id": r["spatial_id"], "camera_distance_m": r["camera_distance_m"],
            "ref_box": f"{(pre['reference_box'] or {}).get('status')} {(pre['reference_box'] or {}).get('reasons')}",
            "ref_mesh": f"{(pre['reference_mesh'] or {}).get('status')} {(pre['reference_mesh'] or {}).get('reasons')}",
            "pose_specific": pre["pose_specific"].get("status"), "pose_reasons": pre["pose_specific"].get("reasons"),
            "pose_warnings": [w for w in pre["pose_specific"].get("warnings", []) if w != "PROBE_POSITION_REUSE"],
            "render_verdict": post.get("verdict"), "render_fails": post.get("fails"),
            "render_unknown": post.get("unknown"), "framing_verdict": fr.get("verdict"), "framing_tier": fr.get("tier"),
            "visible_vertex_fraction": (fr.get("overall") or {}).get("value"),
            "parts_cropped": [p for p, s in (fr.get("parts") or {}).items() if s.get("state") == "cropped"],
            "scene_penetration": (post.get("scene_penetration") or {}).get("status"),
            "scene_penetration_by_object": (post.get("scene_penetration") or {}).get("by_object"),
            "occluded_fraction": (post.get("occlusion_by_photo_objects") or {}).get("occluded_fraction"),
            "legs_ok": all(v.get("reached") and v.get("feet_on_floor") for v in legs.values()) if legs else None,
            "probe_bounds_diff_m": pva.get("bounds_max_abs_diff_m"),
            "probe_capsule_diff_m": (pva.get("capsule_endpoint_max_diff_m") or {}).get("value")})
    with open(out / "sheet.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for x in recs:
            w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                        for k, v in x.items()})
    esc = html.escape
    trs = "".join(
        "<tr>" + "".join(f"<td>{esc(json.dumps(x[k], ensure_ascii=False) if isinstance(x[k], (list, dict)) else str(x[k]))}</td>"
                         for k in cols)
        + f"<td><a href='{esc(x['pose'])}_{esc(x['label'])}/final/final.jpg'><img src='{esc(x['pose'])}_{esc(x['label'])}/final/final.jpg' width=120></a></td></tr>"
        for x in recs)
    (out / "sheet.html").write_text(
        "<!doctype html><meta charset=utf-8><title>pose x position renders</title>"
        "<style>body{font:13px sans-serif;margin:16px}td,th{border:1px solid #ccc;padding:3px;vertical-align:top}"
        "table{border-collapse:collapse}</style><h1>chair2 pose × position renders</h1>"
        "<p>pre-render = predictions (reference box / reference mesh / pose-specific probe). render = actual report. "
        "visible_vertex_fraction = in-frame vertices / all vertices (not area). Naturalness: human review.</p>"
        "<p><img src='sheet.png' style='max-width:100%'></p><table><tr>"
        + "".join(f"<th>{c}</th>" for c in cols) + "<th>final</th></tr>" + trs + "</table>", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
