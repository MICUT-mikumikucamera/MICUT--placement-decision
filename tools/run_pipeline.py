"""포즈 후보 → combo 변환 → pose_ref 부착 → 배치(포즈별 검사·선택) → IK 렌더 → 합성 → 렌더 후 검증 (전체 연결).

  python tools/run_pipeline.py --input-dir data/chair2_v5 --pose-candidates data/chair2_v5_pose/pose_candidates.json \
      --model "model/<file>.vrm" --out out/pipeline_chair2 [--selector jev] [--positions-per-pose 3] \
      [--probe-anchor X,Z] [--max-render-attempts 3]

단계와 담당 코드 (각 단계 코드는 수정하지 않고 호출만 한다):
 1. 변환 (포즈 단계 대신, 임시): presets/tools/combo-to-pose (micut_place/pose_convert.py) → run/poses_runtime/
 2. 부착: run/pose_candidates_with_ref.json (원본 사본, pose_ref·pose_id·ik_supported·conversion)
 3. 탐색 위치: 기준 포즈 규칙 1순위 위치 (place_ref/) 또는 --probe-anchor
 4. 탐색 렌더: tools/probe_pose_bounds.py → probe/pose_bounds.json (캡슐·외형·발)
 5. 배치: python -m micut_place combo --pose-checks --export-options → place/
 6. 렌더·합성: tools/render_vrm.mjs (render_input/spatial_info.json 옆 depth·mask 로 사진 물체 관통 검사 포함),
    tools/finalize.py → attempts/<n>/
 7. 렌더 후 검증: micut_place/render_verify.py. pass_checked 가 아니면 다음 선택지(규칙 순위)로 다시 렌더
    (--max-render-attempts). 끝까지 없으면 억지로 고르지 않고 status=no_verified_render.
결과: pipeline_summary.json, (통과 시) final.jpg·result.json, sheet.png.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from micut_inspect.scene import load_scene  # noqa: E402
from micut_place import combo as CB  # noqa: E402
from micut_place import framing as FR  # noqa: E402
from micut_place import pose_checks as PCK  # noqa: E402
from micut_place import pose_convert as CONV  # noqa: E402
from micut_place import render_verify as RV  # noqa: E402
from micut_place.manifest import load_stand_model  # noqa: E402
from micut_place.stand import StandContext, StandPolicy  # noqa: E402

SCHEMA = "micut.pipeline_run/0.1 (experiment, not agreed)"
LIBRARIES = [ROOT / "presets" / "library" / "presets.json", ROOT / "human" / "data" / "presets_v060.json"]


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def run(cmd, log: Path, timeout=900) -> int:
    t = time.time()
    r = subprocess.run([str(c) for c in cmd], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"$ {' '.join(map(str, cmd))}\n# exit {r.returncode} in {time.time() - t:.1f}s\n"
                   f"--- stdout\n{r.stdout}\n--- stderr\n{r.stderr}", encoding="utf-8")
    return r.returncode


def pick_library(version, explicit):
    if explicit:
        return Path(explicit)
    for p in LIBRARIES:
        if p.is_file() and load(p).get("version") == version:
            return p
    return LIBRARIES[0]


def render_attempt(ri: Path, d: Path, a, scene, ctx, key_parts, probe) -> dict:
    rec = {"render_input": str(ri), "dir": str(d)}
    rec["render_exit"] = run(["node", "tools/render_vrm.mjs", "--model", a.model.resolve(), "--spatial",
                              ri / "spatial_info.json", "--placement", ri / "placement.json", "--photo",
                              (a.input_dir / "image.jpg").resolve(), "--out", d / "render",
                              "--render-scale", a.render_scale], d / "render.log")
    if rec["render_exit"] == 0:
        rec["finalize_exit"] = run(["uv", "run", "--no-project", "--with", "numpy", "--with", "pillow", "--with",
                                    "OpenEXR", "python", "tools/finalize.py", "--render-dir", d / "render",
                                    "--geometry-dir", a.input_dir, "--out", d / "final"], d / "finalize.log")
    rec["verification"] = RV.verify(d / "render", scene, ctx, key_parts, probe, d / "final" / "result.json")
    (d / "render_verification.json").write_text(json.dumps(rec["verification"], ensure_ascii=False, indent=1),
                                                encoding="utf-8")
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", required=True, type=Path, help="geometry.v5 폴더 (image.jpg 포함)")
    ap.add_argument("--pose-candidates", required=True, type=Path)
    ap.add_argument("--model", required=True, type=Path, help="미쿠 VRM (변환기·렌더러 공통)")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--manifest", type=Path, default=ROOT / "data" / "stand_model_manifest.json")
    ap.add_argument("--preset-library", type=Path, help="기본: 후보 preset_library_version 과 같은 버전 라이브러리")
    ap.add_argument("--selector", choices=["rule", "jev"], default="jev")
    ap.add_argument("--positions-per-pose", type=int, default=3)
    ap.add_argument("--probe-anchor", help="탐색 렌더 위치 X,Z. 기본: 기준 포즈 규칙 1순위 위치")
    ap.add_argument("--max-render-attempts", type=int, default=3)
    ap.add_argument("--render-scale", default="1")
    a = ap.parse_args(argv)
    if a.out.exists():
        shutil.rmtree(a.out)
    rundir = a.out / "run"
    rundir.mkdir(parents=True)
    S = {"schema": SCHEMA, "inputs": {"input_dir": str(a.input_dir), "pose_candidates": str(a.pose_candidates),
                                      "pose_candidates_sha256": sha(a.pose_candidates), "model": a.model.name,
                                      "model_sha256": sha(a.model)}, "steps": {}}

    def finish(status, code):
        S["status"] = status
        (a.out / "pipeline_summary.json").write_text(json.dumps(S, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"pipeline: {status} -> {a.out / 'pipeline_summary.json'}")
        return code

    # 1) 변환 (원본 바이트 사본에서)
    src = rundir / "pose_candidates.json"
    shutil.copyfile(a.pose_candidates, src)
    t = time.time()
    conv = CONV.run_converter(src, a.model, rundir / "poses_runtime")
    S["steps"]["convert"] = {"exit": conv["exit"], "seconds": round(time.time() - t, 1),
                             "converter": str(CONV.CONVERTER), "index": conv["index"],
                             "log_tail": conv["log"][-800:] if conv["exit"] not in (0, 2) else None}
    if conv["index"] is None:
        return finish("convert_failed", 1)
    # 2) 부착
    doc = load(src)
    attached, rep = CONV.attach(doc, conv["index"], rundir / "poses_runtime", rundir)
    withref = rundir / "pose_candidates_with_ref.json"
    withref.write_text(json.dumps(attached, ensure_ascii=False, indent=2), encoding="utf-8")
    S["steps"]["attach"] = {"file": str(withref), "report": rep, **{k: attached["_pose_ref_attach"][k] for k in (
        "pose_id_rule", "preset_version_differs", "candidate_preset_library_version")}}
    if not any(r["attached"] for r in rep.values()):
        return finish("no_pose_ref", 1)
    lib = pick_library(doc.get("preset_library_version"), a.preset_library)
    common = ["--input-dir", a.input_dir, "--pose-candidates", withref, "--manifest", a.manifest,
              "--preset-library", lib]
    S["steps"]["preset_library"] = {"path": str(lib), "version": load(lib).get("version")}
    # 3) 탐색 위치
    if a.probe_anchor:
        anchor, how = a.probe_anchor, "--probe-anchor"
    else:
        code = run([sys.executable, "-m", "micut_place", "combo", *common, "--selector", "rule", "--out",
                    a.out / "place_ref"], a.out / "logs" / "place_ref.log")
        dec = load(a.out / "place_ref" / "decision.json")
        ranking = ((dec.get("spatial_pools") or {}).get("stand") or {}).get("summary", {}).get("rule_ranking") or []
        if not ranking:
            S["steps"]["probe_anchor"] = {"status": "unavailable", "place_ref_exit": code,
                                          "reason": "기준 포즈 eligible 서기 위치 없음. --probe-anchor 필요"}
            return finish("probe_anchor_unavailable", 1)
        sp = next(c for c in load(a.out / "place_ref" / "candidates.json") if c["id"] == ranking[0])
        anchor, how = f"{sp['anchor_world_m'][0]},{sp['anchor_world_m'][2]}", f"reference rule rank 1 ({sp['id']})"
    S["steps"]["probe_anchor"] = {"anchor_xz": anchor, "source": how}
    # 4) 탐색 렌더
    code = run([sys.executable, "tools/probe_pose_bounds.py", "--pose-candidates", withref, "--geometry-dir",
                a.input_dir, "--anchor", anchor, "--model", a.model, "--out-dir", a.out / "probe"],
               a.out / "logs" / "probe.log", timeout=3600)
    bounds_f = a.out / "probe" / "pose_bounds.json"
    S["steps"]["probe"] = {"exit": code, "file": str(bounds_f) if bounds_f.is_file() else None,
                           "skipped": load(bounds_f).get("skipped") if bounds_f.is_file() else None}
    if not bounds_f.is_file():
        return finish("probe_failed", 1)
    # 5) 배치
    place = a.out / "place"
    code = run([sys.executable, "-m", "micut_place", "combo", *common, "--selector", a.selector,
                "--positions-per-pose", a.positions_per_pose, "--pose-bounds", bounds_f, "--pose-checks",
                "--export-options", "--out", place], a.out / "logs" / "place.log")
    sel = load(place / "placement_selection.json")
    dec = load(place / "decision.json")
    j = (dec.get("selection") or {}).get("jev") or {}
    S["steps"]["placement"] = {
        "exit": code, "status": sel["status"], "error": sel.get("error"),
        "selection": {k: (dec.get("selection") or {}).get(k) for k in ("status", "source", "combo_id")},
        "jev": {"called": j.get("called"), "transport": j.get("transport"), "fallback_reason": j.get("fallback_reason"),
                "skip_reason": j.get("skip_reason"), "answer": (j.get("response") or {}).get("answers"),
                "options_sent": j.get("options_sent"), "key_to_candidate_id": j.get("key_to_candidate_id")},
        "per_pose": {k: {kk: v.get(kk) for kk in ("status", "reasons", "eligible_positions", "pose_checks")}
                     for k, v in dec.get("per_pose", {}).items()},
        "pose_classification": {c["candidate_id"]: [c["status"], c["reasons"]] for c in dec["pose_classification"]}}
    if sel["status"] != "selected" or not (sel.get("render_request") or {}).get("allowed"):
        return finish("no_placement", 1)
    # 6~7) 렌더 → 합성 → 검증, 실패하면 다음 선택지
    scene = load_scene(a.input_dir)
    CB.apply_depth_validity(scene)
    ctx = StandContext(scene, load_stand_model(a.manifest), StandPolicy())
    bounds = load(bounds_f)["entries"]
    cands = {c["candidate_id"]: c for c in attached["candidates"]}
    chosen = dec["selection"]["combo_id"]
    queue = [(chosen, place / "render_input", "selected")]
    for o in dec.get("options_export") or []:
        if o["combo_id"] != chosen and o["render_input_check"] == "pass":
            queue.append((o["combo_id"], Path(o["dir"]) / "render_input", f"option rank {o['rank']}"))
    def attempt(n, cid_sp, ri, why):
        pid = cid_sp.split("|")[0]
        req = load(ri / "placement.json")
        bkey = f"pose_ref_sha256:{sha(ri / req['pose_ref'])}" if req.get("pose_ref") else None
        probe = PCK.PoseProbe.from_entry(bkey, bounds[bkey]) if bkey in bounds else None
        rec = render_attempt(ri, a.out / "attempts" / f"{n:02d}", a, scene, ctx,
                             FR.key_parts_from_combo(cands[pid].get("combo")), probe)
        rec.update(pose_id=req.get("pose_id"), pose_ref=req.get("pose_ref"))
        return rec

    attempts, accepted = render_queue(queue, attempt, a.max_render_attempts)
    S["steps"]["render"] = {"attempts": attempts, "queue": [q[0] for q in queue],
                            "max_render_attempts": a.max_render_attempts}
    write_sheet(a.out, attempts)
    if accepted is None:
        S["result"] = {"status": "no_verified_render",
                       "note": "렌더 후 필수 검사를 통과한 선택지 없음. 억지로 고르지 않음"}
        return finish("no_verified_render", 1)
    d = Path(accepted["dir"])
    for f in ("final.jpg", "result.json"):
        if (d / "final" / f).is_file():
            shutil.copyfile(d / "final" / f, a.out / f)
    S["result"] = {"status": "done", "combo_id": accepted["combo_id"], "attempt": accepted["attempt"],
                   "final_image": str(a.out / "final.jpg"), "verification": str(d / "render_verification.json"),
                   "note": "pass_checked = 관측 표면·관측 바닥 기준 검사와 화면 기준 통과. 자연스러움은 사람 검토"}
    return finish("done", 0)


def render_queue(queue, attempt_fn, max_attempts: int):
    """선택 결과부터 차례로 렌더·검증한다. pass_checked 가 나오면 멈춘다. 반환: (시도 요약 목록, 통과 기록 또는 None).
    attempt_fn(n, combo_id, render_input_dir, why) -> {"dir", "render_exit", "finalize_exit"?, "verification", ...}"""
    attempts, accepted = [], None
    for n, (cid_sp, ri, why) in enumerate(queue[:max(max_attempts, 1)], 1):
        rec = attempt_fn(n, cid_sp, ri, why)
        rec.update(attempt=n, combo_id=cid_sp, why=why)
        v = rec.get("verification") or {}
        fr = v.get("framing") or {}
        print(f"attempt {n} {cid_sp}: {v.get('verdict')} {v.get('fails', '')} {v.get('unknown', '')}")
        attempts.append({"attempt": n, "combo_id": cid_sp, "why": why, "pose_id": rec.get("pose_id"),
                         "pose_ref": rec.get("pose_ref"), "dir": rec.get("dir"), "render_exit": rec.get("render_exit"),
                         "finalize_exit": rec.get("finalize_exit"), "verdict": v.get("verdict"),
                         "fails": v.get("fails"), "unknown": v.get("unknown"), "framing": fr.get("verdict"),
                         "visible_vertex_fraction": (fr.get("overall") or {}).get("value"),
                         "scene_penetration": (v.get("scene_penetration") or {}).get("status"),
                         "occluded_fraction": (v.get("occlusion_by_photo_objects") or {}).get("occluded_fraction")})
        if v.get("verdict") == "pass_checked":
            accepted = rec
            break
    return attempts, accepted


def write_sheet(out: Path, attempts: list[dict]):
    if not attempts:
        return
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 13)
    except OSError:
        font = ImageFont.load_default()
    tw, th = 300, 400
    sheet = Image.new("RGB", (tw * len(attempts), th + 70), "white")
    dr = ImageDraw.Draw(sheet)
    for k, r in enumerate(attempts):
        img = Path(r["dir"]) / "final" / "final.jpg"
        if img.is_file():
            with Image.open(img) as im:
                sheet.paste(im.convert("RGB").resize((tw - 4, th - 4)), (k * tw + 2, 2))
        col = (40, 160, 60) if r["verdict"] == "pass_checked" else (200, 40, 40)
        dr.rectangle([k * tw + 1, 1, k * tw + tw - 1, th - 1], outline=col, width=3)
        for i, line in enumerate([f"#{r['attempt']} {r['combo_id']}", f"{r['verdict']} {r['fails'] or ''}",
                                  f"vtx {r['visible_vertex_fraction']} occl {r['occluded_fraction']}"]):
            dr.text((k * tw + 4, th + 4 + i * 20), str(line)[:46], fill="black", font=font)
    sheet.save(out / "sheet.png")


if __name__ == "__main__":
    raise SystemExit(main())
