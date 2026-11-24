"""CLI.

  # 수동: 분석 도구에서 고른 바닥 픽셀 (u=열, v=행)
  python -m micut_place manual --input-dir data --manifest data/stand_model_manifest.json --pick 150,900 --out out/manual
  # 자동: 격자 후보 생성·검사 후 규칙 또는 Jev 선택
  python -m micut_place auto --input-dir data --manifest data/stand_model_manifest.json --selector jev --out out/auto
  # 렌더 보고서와 외형 상자 근사 비교
  python -m micut_place compare-render --decision out/manual/decision.json --render-report out/render/vrm_render_report.json
  # 실제 메시 검사: --shape out/stand_shape/stand_shape.npz (tools/export_stand_shape.py 로 생성)
  # 깊이 반영 합성: python -m micut_place compose --input-dir data --manifest M --shape S --render-dir R --out O
  # Jev 실제 API 연결 확인 (장면 데이터 없음): python -m micut_place jev-ping
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from micut_inspect.scene import InputError, load_scene

from . import jev as J
from .export import (DECISION_SCHEMA, compare_with_render, input_identity, load_render_report, write_outputs)
from .manifest import ManifestError, load_stand_model
from .overlay import render_stand_overlay
from .select import RANK_VERSION, rank
from .shape import load_stand_shape
from .stand import StandContext, StandPolicy, grid_candidates, manual_candidate, policy_dict

# 수동 연결 테스트에서도 내보내지 않는 사유: anchor 자체가 관측된 바닥점이 아님
_NOT_A_FLOOR_POINT = {"OUTSIDE_IMAGE", "INVALID_DEPTH_PIXEL", "OUTSIDE_CANDIDATE", "UNSUPPORTED_OBJECT",
                      "GROUND_HEIGHT_MISMATCH", "EXCLUDED_ZONE", "FACING_UNDEFINED"}


def _pick(s):
    try:
        u, v = (int(x) for x in s.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(f"'u,v' 정수 픽셀 인덱스: {s!r}")
    return u, v


def _render_arg(s):
    if "=" not in s:
        raise argparse.ArgumentTypeError("CAND_ID=PATH 형식")
    cid, path = s.split("=", 1)
    return cid, Path(path)


def scene_state(scene, model, mesh: bool = False) -> str:
    labels = ", ".join(o["label"] for _, o in sorted(scene.objects.items()))
    gp = scene.info.get("ground_plane", {})
    w, h = scene.size
    return (f"Indoor photo {w}x{h} px without people. Segmentation labels present (one instance each): {labels}. "
            f"Camera about {float(scene.t[1]):.2f} m above the floor, pitched down about "
            f"{gp.get('camera_pitch_down_deg', 'unknown')} degrees. Character: one standing figure, "
            f"{model.height_m:.2f} m tall including hair, rotated to face the camera. "
            "All options already passed code checks for observed floor support (approximate), "
            "the table base / unclassified ground and observed raised obstacles. "
            + ("Framing numbers come from projecting the exact character mesh (hair, costume and hands included). "
               "Hidden fractions compare the character with measured photo depth. "
               "Unknown: lighting, room style, hidden geometry behind objects."
               if mesh else
               "Framing numbers come from a conservative box that includes hair, costume and hands, "
               "so 'possibly cropped' is uncertain. Unknown: lighting, room style, hidden geometry behind objects, "
               "exact character silhouette."))


def _apply_render_reports(cands: dict, reports: list, scene) -> dict:
    """렌더 보고서로 화면 판정을 확정한다 (공통 정책 framing.py). 예측은 framing_policy 에 그대로 남는다.
    기준 포즈(stand_default) 렌더 기준이라 핵심 부위 = 얼굴·몸통."""
    from . import framing as FR
    from .stand import StandContext
    out = {}
    for cid, path in reports:
        if cid not in cands:
            raise SystemExit(f"--render-report: 후보 {cid} 없음")
        rep = load_render_report(path)
        c = cands[cid]
        cmp = compare_with_render(c, rep)
        rendered = FR.from_render(rep["raw"], rep["manifest"], scene, [])
        rendered.update(status="in_frame" if rep["fully_in_frame"] else "cropped", source=rep["path"],
                        manifest=rep["manifest_path"], comparison=cmp)
        StandContext.apply_render_framing(c, rendered)
        out[cid] = cmp
    return out


def _mock_transport(path: Path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))

    def send(payload, cfg):
        if isinstance(data, dict) and "__raise__" in data:
            raise J.JevError(data["__raise__"], "mock")
        return data
    return send


def run_sit(args) -> int:
    from micut_ik.contracts import pose_registry
    from . import sit as S
    from .shape import load_pose_shape
    if args.out.resolve() == args.input_dir.resolve():
        print("ERROR --out 은 입력 폴더와 달라야 합니다", file=sys.stderr)
        return 2
    try:
        scene = load_scene(args.input_dir, args.image)
        model = load_stand_model(args.manifest)
        pose_info, shape = None, None
        if args.shape:
            if not args.shape_manifest:
                raise ManifestError("--shape 에는 --shape-manifest 가 필요")
            man = json.loads(args.shape_manifest.read_text(encoding="utf-8"))
            if man.get("anchor_type") != "pelvis_seat_contact":
                raise ManifestError(f"shape manifest 가 착석 포즈가 아님: {man.get('pose_id')}")
            shape = load_pose_shape(args.shape, man)
            pose_info = S.PoseShapeInfo.from_manifest(man)
    except (InputError, ManifestError) as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 2
    poses = pose_registry()
    policy = S.SitPolicy.from_file(args.policy, poses["sit_default"])
    ctx = StandContext(scene, model, StandPolicy(), shape)
    sctx = S.SitContext(ctx, policy, pose_info)
    cands, seats = S.sit_candidates(sctx, set(args.seat) if args.seat else None)
    ident = input_identity(scene, model)
    if shape is not None:
        ident["pose_shape"] = {"path": shape.path, "sha256": shape.sha256, "manifest": str(args.shape_manifest),
                               "support_height_m": pose_info.support_height_m, "notes": shape.notes}
    ranked = S.rank([c for c in cands if c["status"] == "eligible"], scene.size[0])
    if args.selector == "rule" or shape is None:
        sel = ({"status": "selected", "source": "rule", "candidate": ranked[0], "reason_codes": [],
                "jev": {"called": False, "skip_reason": "SELECTOR_RULE" if shape is not None else "NO_SHAPE"}}
               if ranked else {"status": "no_valid_candidate", "source": None, "candidate": None,
                               "reason_codes": ["NO_VALID_CANDIDATE"]})
    else:
        cfg = J.JevConfig(model=args.jev_model, timeout_s=args.jev_timeout, max_options=args.jev_max_options,
                          min_confidence=args.jev_min_confidence)
        transport, kind = ((_mock_transport(args.jev_mock), "mock") if args.jev_mock
                           else J.transport_from_env(cfg, args.jev_key_file))
        state = scene_state(scene, model, True).replace("one standing figure", "one seated figure (sit_default)")
        sel = J.choose(ranked, state, cfg, transport, kind, S.summarize, S.SIT_INSTRUCTIONS, "sit_position",
                       S.SIT_RANK_VERSION)
    cand = sel.get("candidate")
    sel["candidate_id"] = cand["id"] if cand else None
    sel.update(action="sit", pose_id=policy.pose_id, facing_rule="world_direction")
    decision = {"schema": DECISION_SCHEMA, "mode": "sit", "input": ident, "input_issues": [vars(i) for i in scene.issues],
                "check_mode": "mesh" if shape is not None else "geometry_only (렌더 메시 전)",
                "policy": S.policy_dict(policy), "rank_version": S.SIT_RANK_VERSION, "seats": seats,
                "candidate_summary": {
                    "generated": len(cands), "eligible": len(ranked),
                    "rejection_reason_counts": dict(Counter(r for x in cands for r in x["reasons"]).most_common()),
                    "rule_ranking": [x["id"] for x in ranked]},
                "selection": sel}
    if shape is None and ranked:
        decision["next_step"] = ("렌더러로 이 후보의 포즈 메시를 내보낸 뒤 --shape/--shape-manifest 로 다시 실행 "
                                 "(render_input/placement.json + render_stand.py --inspect-only --export-shape)")
    written = write_outputs(args.out, scene, model, decision, cands)
    print(f"selection: {sel['status']} source={sel.get('source')} candidate={sel['candidate_id']}")
    if "jev" in sel:
        jj = sel["jev"]
        print(f"jev: transport={jj.get('transport')} called={jj.get('called')} "
              f"fallback={jj.get('fallback_reason')} skip={jj.get('skip_reason')}")
    cs = decision["candidate_summary"]
    print(f"seats: {[ (x['seat_id'], x['height_m']) for x in seats]}")
    print(f"candidates: generated={cs['generated']} eligible={cs['eligible']} reasons={cs['rejection_reason_counts']}")
    for k, p in written.items():
        print(f"wrote {k}: {p}")
    return 0 if sel["status"] == "selected" else 1


def _export_view_options(args, options, scene, ctx, pose, pose_meta, CB, PS) -> list[dict]:
    """비교 실험용: 선택지마다 options/<순번>_<포즈>_<위치>/ 에 결과와 render_input 을 쓰고 IK 렌더 전 검사를 한다."""
    import shutil
    root = args.out / "options"
    if root.exists():
        shutil.rmtree(root)
    rows = []
    for k, c in enumerate(options, 1):
        d = root / f"{k:02d}_{c['class']['candidate_id']}_{c['spatial']['id']}"
        doc = CB.selection_output({"source": "option_export", "candidate": c}, scene, ctx.floor_cand_id, pose,
                                  pose_meta)
        req = PS.render_request_doc(c, doc["placement"], doc["placement_frame"]["facing_rule"])
        chk = PS.write_render_input(d, scene.input_dir, req, c["class"]["pose_source"], args.pose_registry)
        if chk["status"] == "pass":
            CB.open_render_request(doc, req, chk)
        else:
            doc["render_request"] = {"allowed": False, "reason_code": "RENDER_INPUT_CHECK_FAILED", "check": chk}
        doc["status"] = "option_export (비교용, 선택 결과 아님)"
        (d / "placement_selection.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        rows.append({"rank": k, "combo_id": c["id"], "dir": str(d), "render_input_check": chk["status"],
                     "score": c["score"]["total"]})
    return rows


def run_combo(args) -> int:
    """포즈 후보(micut.pose_candidates/0.2) × geometry.v5 → 조합 선택. 출력은 제안 형식 (combo.py 참고)."""
    import copy

    from micut_ik.contracts import pose_registry
    from . import combo as CB
    from . import pose_source as PS
    from . import sit as S
    from .shape import load_pose_shape

    if args.out.resolve() == args.input_dir.resolve():
        print("ERROR --out 은 입력 폴더와 달라야 합니다", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    for stale in ("placement_selection.json", "decision.json", "candidates.json"):
        (args.out / stale).unlink(missing_ok=True)
    # 이전 실행(stand/sit/combo)의 렌더 입력이 남아 이번 결과와 섞여 렌더되지 않게 지운다
    removed_render_input = PS.remove_render_input(args.out)
    if (args.out / "options").is_dir():  # 이전 실험의 선택지별 렌더 입력
        import shutil
        shutil.rmtree(args.out / "options")
        removed_render_input.append(str(args.out / "options"))
    for f in removed_render_input:
        print(f"removed stale {f}")
    try:
        registry = pose_registry(args.pose_registry)
        scene = load_scene(args.input_dir, args.image)
        geo = CB.geometry_summary(scene)
        validity = CB.apply_depth_validity(scene)
        model = load_stand_model(args.manifest)
        pose = CB.load_pose_candidates(args.pose_candidates)
        lib = CB.load_library(args.preset_library)
        stand_shape = load_stand_shape(args.stand_shape, model) if args.stand_shape else None
        sit_shape, sit_info = None, None
        if args.sit_shape:
            if not args.sit_shape_manifest:
                raise ManifestError("--sit-shape 에는 --sit-shape-manifest 가 필요")
            man = json.loads(args.sit_shape_manifest.read_text(encoding="utf-8"))
            if man.get("anchor_type") != "pelvis_seat_contact":
                raise ManifestError(f"sit shape manifest 가 착석 포즈가 아님: {man.get('pose_id')}")
            sit_shape, sit_info = load_pose_shape(args.sit_shape, man), S.PoseShapeInfo.from_manifest(man)
    except (InputError, ManifestError, CB.ComboInputError) as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 2
    pose_orig = copy.deepcopy(pose)
    pose_meta = {"path": str(args.pose_candidates), "sha256": CB.sha256(args.pose_candidates),
                 "schema_version": pose["schema_version"], "job_id": pose.get("job_id"),
                 "preset_library_version": pose.get("preset_library_version"), "model": pose.get("model"),
                 "person": pose.get("person"), "scene": pose.get("scene")}
    lib_ok = (pose.get("preset_library_version") == lib.get("version") and pose.get("model") == lib.get("model"))
    ident = input_identity(scene, model)
    ident.update(pose_candidates=pose_meta,
                 preset_library={"path": str(args.preset_library), "sha256": CB.sha256(args.preset_library),
                                 "version": lib.get("version"), "model": lib.get("model"),
                                 "matches_pose_candidates": lib_ok})
    decision = {"schema": CB.DECISION_SCHEMA, "mode": "combo", "input": ident,
                "input_issues": [vars(i) for i in scene.issues], "geometry_v5": geo, "depth_validity": validity,
                "rank_version": CB.COMBO_RANK_VERSION, "removed_stale_render_input": removed_render_input}

    def finish(out_doc, cands, code):
        bad = CB.render_guard_violations(out_doc, args.out)
        if bad:  # 내부 오류: 검증되지 않은 렌더 요청은 쓰지 않는다
            PS.remove_render_input(args.out)
            print("ERROR combo 렌더 요청 검사 실패: " + "; ".join(bad), file=sys.stderr)
            return 3
        decision["result"] = out_doc
        (args.out / "placement_selection.json").write_text(json.dumps(out_doc, ensure_ascii=False, indent=2),
                                                           encoding="utf-8")
        (args.out / "decision.json").write_text(json.dumps(decision, ensure_ascii=False, indent=2, default=str),
                                                encoding="utf-8")
        (args.out / "candidates.json").write_text(json.dumps(cands, ensure_ascii=False, indent=2), encoding="utf-8")
        assert pose == pose_orig, "포즈 후보 입력이 변경됨"
        err = out_doc.get("error") or {}
        print(f"status: {out_doc['status']} " + (f"error={err.get('code')} kind={err.get('kind')}" if err else
              f"pose={out_doc['pose_candidate']['candidate_id']} action={out_doc['placement']['action']} "
              f"spatial={out_doc['placement_frame']['spatial_candidate_id']} selection={out_doc['placement']['selection']}"))
        for k in ("placement_selection.json", "decision.json", "candidates.json"):
            print(f"wrote {args.out / k}")
        if (out_doc.get("render_request") or {}).get("allowed"):
            print(f"wrote {args.out / 'render_input' / 'placement.json'} (IK 렌더 전 검사 통과, 렌더는 실행 안 함)")
        return code

    decision["pairing"] = pairing = CB.check_pairing(pose, scene, args.job_id)
    if pairing["status"] == "mismatch":
        return finish(CB.failure_output("INPUT_MISMATCH", "input_mismatch", "기하와 포즈 후보가 같은 사진·작업이 아님",
                                        pairing["conflicts"], pose), [], 1)
    if not pose["candidates"]:
        return finish(CB.failure_output("NO_POSE_CANDIDATES", "insufficient_info", "포즈 후보 없음",
                                        pose.get("failure"), pose), [], 1)
    classes = [CB.classify(c, lib, lib_ok) for c in pose["candidates"]]
    decision["pose_classification"] = classes
    ids = [c["candidate_id"] for c in classes]
    if len(set(ids)) != len(ids):
        print("ERROR candidate_id 중복", file=sys.stderr)
        return 2
    # 포즈 출처: pose_ref 또는 combo 해시가 같은 등록 포즈. 없으면 미지원(다른 포즈로 대체하지 않음)
    decision["pose_sources"] = sources = PS.resolve_sources(pose, args.pose_candidates, classes, registry,
                                                            args.pose_registry)
    PS.apply_sources(classes, sources)
    supported = [c for c in classes if c["status"] == "supported"]
    try:
        ctx = StandContext(scene, model, StandPolicy(), stand_shape) if supported else None
    except ValueError as e:  # NO_FLOOR
        decision["per_pose"] = {c["candidate_id"]: {"status": "not_evaluated"} for c in classes}
        return finish(CB.failure_output("FLOOR_NOT_FOUND", "insufficient_info", "바닥 후보를 하나로 정할 수 없음",
                                        str(e), pose), [], 1)
    pools = {}
    if any(c["action"] == "stand" for c in supported):
        pools["stand"] = CB.stand_pool(ctx)
    sit_ctx = None
    for rng in sorted({tuple(c["seat_height_m"]) for c in supported if c["action"] == "sit"}):
        if sit_ctx is None:
            sit_ctx = ctx if stand_shape is None and sit_shape is None else StandContext(scene, model, StandPolicy(),
                                                                                         sit_shape)
        pools[("sit", rng)] = CB.sit_pool(sit_ctx, rng, sit_info)
    decision["spatial_pools"] = {CB._pool_key(k): {kk: v for kk, v in p.items() if kk not in ("candidates", "ranked")}
                                 for k, p in pools.items()}
    all_spatial = [c for p in pools.values() for c in p["candidates"]]
    combos, per_pose = CB.build_combos(pose, classes, pools)
    decision["combo_ranking"] = [{"id": c["id"], "rank_key": list(CB.combo_rank_key(c))} for c in combos]
    view = args.positions_per_pose > 1 or args.pose_bounds is not None or args.pose_checks
    max_options = args.jev_max_options
    if view:  # 포즈 × 위치 (실험): 기존 1위치 순위는 비교용으로 남긴다
        from . import pose_view as PV
        policy = PV.load_policy(args.view_policy)
        policy["positions_per_pose"] = args.positions_per_pose
        bounds = PV.load_bounds(args.pose_bounds)
        ctxs = {k: (ctx if k == "stand" else sit_ctx) for k in pools}
        before = [c["id"] for c in combos]
        if args.pose_checks:
            # 포즈별 지지·장애물·화면 검사 (탐색 렌더 manifest). 기준 포즈 결과는 비교용으로 각 후보 reference 에 남는다
            combos, per_pose, records = CB.build_pose_check_combos(pose, classes, pools, ctx, scene, model, bounds,
                                                                   policy)
            (args.out / "pose_checks.json").write_text(json.dumps(
                {"schema": "micut.pose_checks/0.1 (experiment, not agreed)", "poses": records},
                ensure_ascii=False, indent=1), encoding="utf-8")
            decision["pose_checks"] = {"file": str(args.out / "pose_checks.json"),
                                       "summaries": {k: v["summary"] for k, v in records.items()},
                                       "data": {k: v["data"] for k, v in records.items()},
                                       "key_parts": {k: v["key_parts"] for k, v in records.items()}}
        else:
            combos, per_pose = CB.build_view_combos(pose, classes, pools, ctxs, scene, {"stand": model, "sit": model},
                                                    bounds, policy)
        max_options = policy["max_options"]
        decision["view"] = {"schema": PV.SCHEMA, "policy": policy, "rank_version": CB.VIEW_RANK_VERSION,
                            "pose_bounds_file": str(args.pose_bounds) if args.pose_bounds else None,
                            "rank_before_single_position": before,
                            "rank_after_view": [{"id": c["id"], "score": c["score"]} for c in combos],
                            "options_total": len(combos), "options_sent_limit": max_options,
                            "options_beyond_limit": [c["id"] for c in combos[max_options:]]}
    decision["per_pose"] = per_pose
    if not combos:
        code, kind = CB.failure_kind(per_pose, classes)
        return finish(CB.failure_output(code, kind, "배치할 수 있는 포즈·위치 조합 없음", per_pose, pose), all_spatial, 1)

    cfg = J.JevConfig(model=args.jev_model, timeout_s=args.jev_timeout, max_options=max_options,
                      min_confidence=args.jev_min_confidence)
    transport, kind = None, "none"
    if args.selector == "jev":
        transport, kind = ((_mock_transport(args.jev_mock), "mock") if args.jev_mock
                           else J.transport_from_env(cfg, args.jev_key_file))
    if view and args.export_options:
        decision["options_export"] = _export_view_options(args, combos[:max_options], scene, ctx, pose, pose_meta, CB, PS)
    sel = CB.select(combos, scene, args.selector, cfg, transport, kind, view=view, pose_checks=args.pose_checks)
    chosen = sel.pop("candidate")
    decision["selection"] = {**sel, "combo_id": chosen["id"]}
    sel["candidate"] = chosen
    out_doc = CB.selection_output(sel, scene, ctx.floor_cand_id, pose, pose_meta)
    out_doc["pairing"] = {k: pairing[k] for k in ("status", "limitations")}
    request = PS.render_request_doc(chosen, out_doc["placement"], out_doc["placement_frame"]["facing_rule"])
    check = PS.write_render_input(args.out, scene.input_dir, request, chosen["class"]["pose_source"],
                                  args.pose_registry)
    decision["render_input"] = {"request": request, **check}
    if check["status"] != "pass":
        return finish(CB.failure_output("RENDER_INPUT_CHECK_FAILED", "check_failed",
                                        "선택한 포즈의 렌더 입력이 IK 렌더 전 검사를 통과하지 못함", check, pose),
                      all_spatial, 1)
    CB.open_render_request(out_doc, request, check)
    return finish(out_doc, all_spatial, 0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="micut_place", description="미컷 기본 서기 배치")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("manual", "auto", "compose"):
        p = sub.add_parser(name)
        p.add_argument("--input-dir", required=True, type=Path)
        p.add_argument("--image", type=Path)
        p.add_argument("--manifest", required=True, type=Path)
        p.add_argument("--shape", type=Path, required=name == "compose",
                       help="tools/export_stand_shape.py 의 stand_shape.npz. 주면 실제 메시로 검사")
        p.add_argument("--out", required=True, type=Path)
        if name == "compose":
            continue
        p.add_argument("--policy", type=Path, help="StandPolicy JSON (기본값 덮어쓰기)")
        p.add_argument("--render-report", action="append", type=_render_arg, default=[],
                       help="CAND_ID=렌더 보고서 경로. 렌더가 잘림을 보고한 후보는 제외")
    m = sub.choices["manual"]
    m.add_argument("--pick", required=True, type=_pick)
    m.add_argument("--connection-test", action="store_true",
                   help="배치 검사 실패여도 관측 바닥점이면 렌더 입력을 내보냄 (연결 확인용, 유효 배치 아님)")
    a = sub.choices["auto"]
    a.add_argument("--selector", choices=["rule", "jev"], default="jev")
    a.add_argument("--jev-model", default="jev-latest")
    a.add_argument("--jev-timeout", type=float, default=20.0)
    a.add_argument("--jev-retries", type=int, default=0)
    a.add_argument("--jev-min-confidence", type=float, default=None)
    a.add_argument("--jev-max-options", type=int, default=8)
    a.add_argument("--jev-mock", type=Path, help="실제 API 대신 이 JSON 을 응답으로 사용 (테스트)")
    a.add_argument("--jev-key-file", type=Path, help=f"키 파일 (기본: 환경 변수 {J.API_KEY_ENV}, 없으면 "
                                                     f"{J.DEFAULT_KEY_FILE})")
    jp = sub.add_parser("jev-ping", help="실제 API 연결·인증·응답 형식 확인 (장면 데이터 미전송, 배치 결정 아님)")
    jp.add_argument("--jev-key-file", type=Path)
    jp.add_argument("--jev-model", default="jev-latest")
    jp.add_argument("--jev-timeout", type=float, default=20.0)
    jp.add_argument("--out", type=Path)
    sub.choices["compose"].add_argument("--render-dir", required=True, type=Path,
                                        help="렌더러 출력 폴더 (character.png, model_manifest.json)")
    sub.choices["compose"].add_argument("--depth-margin", type=float, default=0.03)
    sub.choices["compose"].add_argument("--front-label", action="append", default=[],
                                        help="깊이와 무관하게 캐릭터 앞에 둘 물체 라벨 (예: table). 연출용")
    st = sub.add_parser("sit", help="착석(sit_default) 후보 생성·검사·선택")
    st.add_argument("--input-dir", required=True, type=Path)
    st.add_argument("--image", type=Path)
    st.add_argument("--manifest", required=True, type=Path, help="서기 manifest (모델 ID·키 확인용)")
    st.add_argument("--shape", type=Path, help="렌더러 --export-shape 의 shape.npz (같은 포즈)")
    st.add_argument("--shape-manifest", type=Path, help="같은 렌더의 model_manifest.json (발 접촉점·몸 캡슐)")
    st.add_argument("--policy", type=Path, help="SitPolicy JSON")
    st.add_argument("--seat", type=int, action="append", help="이 좌석 후보 ID 만 (반복 가능)")
    st.add_argument("--out", required=True, type=Path)
    st.add_argument("--selector", choices=["rule", "jev"], default="jev")
    st.add_argument("--jev-model", default="jev-latest")
    st.add_argument("--jev-timeout", type=float, default=20.0)
    st.add_argument("--jev-max-options", type=int, default=8)
    st.add_argument("--jev-min-confidence", type=float, default=None)
    st.add_argument("--jev-mock", type=Path)
    st.add_argument("--jev-key-file", type=Path)
    cb = sub.add_parser("combo", help="포즈 후보(micut.pose_candidates/0.2) × geometry.v5 → 포즈·위치 조합 선택 (제안 형식)")
    cb.add_argument("--input-dir", required=True, type=Path, help="geometry.v5 결과 폴더")
    cb.add_argument("--image", type=Path)
    cb.add_argument("--pose-candidates", required=True, type=Path)
    cb.add_argument("--preset-library", type=Path, default=Path(__file__).resolve().parents[1] / "human/data/presets_v060.json",
                    help="micut-pose-combo/0.6 프리셋 라이브러리 JSON (base 정의로 서기·착석 판단)")
    cb.add_argument("--manifest", required=True, type=Path, help="서기 manifest (stand_default 기준 외형·모델 ID)")
    cb.add_argument("--stand-shape", type=Path, help="stand_default shape.npz (주면 서기 메시 검사)")
    cb.add_argument("--sit-shape", type=Path, help="sit_default 렌더 shape.npz (주면 착석 메시 검사)")
    cb.add_argument("--sit-shape-manifest", type=Path)
    cb.add_argument("--job-id", help="오케스트레이터가 아는 job_id. 주면 포즈 후보 job_id 와 대조")
    cb.add_argument("--out", required=True, type=Path)
    cb.add_argument("--selector", choices=["rule", "jev"], default="jev")
    cb.add_argument("--jev-model", default="jev-latest")
    cb.add_argument("--pose-registry", type=Path, default=Path(__file__).resolve().parents[1] / "poses",
                    help="등록 포즈 폴더 (IK 와 같은 poses/). combo 해시가 같은 등록 포즈만 pose_id 로 사용")
    cb.add_argument("--positions-per-pose", type=int, default=1,
                    help="(실험) 포즈마다 서로 다른 위치를 최대 N 곳 선택지로 (2 이상이면 포즈 × 위치 모드)")
    cb.add_argument("--pose-bounds", type=Path,
                    help="(실험) tools/probe_pose_bounds.py 출력. 포즈별 외형 상자로 화면 판정. 없으면 포즈별 판정 unknown")
    cb.add_argument("--view-policy", type=Path, help="(실험) pose_view.DEFAULT_POLICY 덮어쓰기 JSON")
    cb.add_argument("--pose-checks", action="store_true",
                    help="(실험) --pose-bounds(0.2, 캡슐·발 포함)로 포즈별 지지·장애물·화면 검사. 데이터 없는 포즈는 unknown")
    cb.add_argument("--export-options", action="store_true",
                    help="(실험) 선택지마다 options/<순번>_<포즈>_<위치>/render_input 을 쓰고 IK 렌더 전 검사")
    cb.add_argument("--jev-timeout", type=float, default=20.0)
    cb.add_argument("--jev-max-options", type=int, default=8)
    cb.add_argument("--jev-min-confidence", type=float, default=None)
    cb.add_argument("--jev-mock", type=Path)
    cb.add_argument("--jev-key-file", type=Path)
    c = sub.add_parser("compare-render")
    c.add_argument("--decision", required=True, type=Path)
    c.add_argument("--render-report", required=True, type=Path)
    args = ap.parse_args(argv)

    if args.cmd == "compare-render":
        d = json.loads(args.decision.read_text(encoding="utf-8"))
        cand = d["selection"].get("candidate")
        if not cand:
            print("decision 에 선택 후보 없음", file=sys.stderr)
            return 2
        print(json.dumps(compare_with_render(cand, load_render_report(args.render_report)), ensure_ascii=False,
                         indent=2))
        return 0

    if args.cmd == "sit":
        return run_sit(args)

    if args.cmd == "combo":
        if args.pose_checks and not args.pose_bounds:
            ap.error("--pose-checks 에는 --pose-bounds 가 필요")
        return run_combo(args)

    if args.cmd == "jev-ping":
        cfg = J.JevConfig(model=args.jev_model, timeout_s=args.jev_timeout)
        try:
            transport, kind = J.transport_from_env(cfg, args.jev_key_file)
        except J.JevError as e:
            print(f"ERROR {e}", file=sys.stderr)
            return 2
        if transport is None:
            print(f"ERROR NO_API_KEY: 환경 변수 {J.API_KEY_ENV} 또는 {J.DEFAULT_KEY_FILE} 없음", file=sys.stderr)
            return 2
        res = {"transport": kind, **J.ping(cfg, transport)}
        text = json.dumps(res, ensure_ascii=False, indent=2)
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / "jev_ping.json").write_text(text, encoding="utf-8")
        print(text)
        return 0 if res["ok"] else 1

    if args.out.resolve() == args.input_dir.resolve():
        ap.error("--out 은 입력 폴더와 달라야 합니다")
    try:
        scene = load_scene(args.input_dir, args.image)
        model = load_stand_model(args.manifest)
        shape = load_stand_shape(args.shape, model) if args.shape else None
    except (InputError, ManifestError) as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 2
    if args.cmd == "compose":
        from .compose import compose
        report = compose(scene, shape, args.render_dir, args.out, args.depth_margin, tuple(args.front_label))
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    policy = StandPolicy.from_file(args.policy)
    ctx = StandContext(scene, model, policy, shape)
    ident = input_identity(scene, model)
    if shape is not None:
        ident["stand_shape"] = {"path": shape.path, "sha256": shape.sha256, "notes": shape.notes}
    decision = {"schema": DECISION_SCHEMA, "mode": args.cmd, "input": ident,
                "check_mode": "mesh" if shape is not None else "box",
                "input_issues": [vars(i) for i in scene.issues], "model_notes": model.notes,
                "policy": policy_dict(policy), "rank_version": RANK_VERSION}

    if args.cmd == "manual":
        cand = manual_candidate(ctx, *args.pick)
        cands = [cand]
        render_cmp = _apply_render_reports({cand["id"]: cand}, args.render_report, scene)
        if cand["status"] == "eligible":
            sel = {"status": "selected", "source": "manual", "reason_codes": []}
        elif cand["status"] == "unknown":
            sel = {"status": "unknown", "source": "manual", "reason_codes": cand.get("unknown", []),
                   "note": "필수 실패는 없지만 화면 판정이 unknown. 렌더 보고서(--render-report)로 확인 전에는 선택하지 않음"}
        elif args.connection_test and not (set(cand["reasons"]) & _NOT_A_FLOOR_POINT):
            sel = {"status": "exported_for_connection_test", "source": "manual", "reason_codes": cand["reasons"],
                   "note": "배치 검사 실패 위치. 렌더 연결 확인용이며 유효 배치로 쓰지 않음"}
        else:
            sel = {"status": "rejected", "source": "manual", "reason_codes": cand["reasons"]}
        highlight = cand
    else:
        cands = grid_candidates(ctx)
        by_id = {x["id"]: x for x in cands}
        render_cmp = _apply_render_reports(by_id, args.render_report, scene)
        ranked = rank([x for x in cands if x["status"] == "eligible"], scene.size[0])
        if args.selector == "rule":
            if ranked:
                sel = {"status": "selected", "source": "rule", "candidate": ranked[0], "reason_codes": [],
                       "jev": {"called": False, "skip_reason": "SELECTOR_RULE"}}
            else:
                sel = {"status": "no_valid_candidate", "source": None, "candidate": None,
                       "reason_codes": ["NO_VALID_CANDIDATE"]}
        else:
            cfg = J.JevConfig(model=args.jev_model, timeout_s=args.jev_timeout, retries=args.jev_retries,
                              min_confidence=args.jev_min_confidence, max_options=args.jev_max_options)
            if args.jev_mock:
                transport, kind = _mock_transport(args.jev_mock), "mock"
            else:
                transport, kind = J.transport_from_env(cfg, args.jev_key_file)
            sel = J.choose(ranked, scene_state(scene, model, shape is not None), cfg, transport, kind)
        cand = sel.pop("candidate", None)
        highlight = cand
        decision["candidate_summary"] = {
            "generated": len(cands), "eligible": len(ranked),
            "rejection_reason_counts": dict(Counter(r for x in cands for r in x["reasons"]).most_common()),
            "unknown": len([x for x in cands if x["status"] == "unknown"]),
            "unknown_reason_counts": dict(Counter(r for x in cands for r in x.get("unknown", [])).most_common()),
            "near_misses_single_reason": sorted(
                [{"id": x["id"], "reason": x["reasons"][0]} for x in cands if len(x["reasons"]) == 1
                 and x["reasons"][0] != "OUTSIDE_IMAGE"], key=lambda r: (r["reason"], r["id"])),
            "rule_ranking": [x["id"] for x in ranked]}
        if not ranked:
            # 실패를 감추려고 크기·정책을 바꾸지 않는다
            decision["candidate_summary"]["no_candidate_explanation"] = (
                "모든 격자 후보가 필수 조건을 통과하지 못함. 캐릭터 축소나 조건 완화 없이 실패로 반환")
        sel["candidate"] = cand
    if args.cmd == "manual":
        sel["candidate"] = cand
    sel["candidate_id"] = cand["id"] if cand else None
    sel.update(action="stand", pose_id="stand_default", facing_rule="look_at_camera")
    decision["selection"] = sel
    if render_cmp:
        decision["render_comparison"] = render_cmp
    if cand:
        decision["verification"] = {
            "approx_or_assumed": [k for k, v in cand["checks"].items()
                                  if v.get("status") in ("approx_pass", "possibly_cropped", "pass_observed_points",
                                                         "warn", "measured")],
            "unknown_or_not_checked": [k for k, v in cand["checks"].items()
                                       if v.get("status") in ("unknown", "not_checked")],
            "note": "수치 검사 통과는 실세계 치수 정확도·렌더 성공을 뜻하지 않음"}

    written = write_outputs(args.out, scene, model, decision, cands)
    notes = [f"policy {policy.version}", f"rank {RANK_VERSION}", "",
             "box = manifest appearance bounds", "  (hair/costume/hands, approx.)",
             "arrow = look_at_camera facing", "", f"selection: {sel['status']}",
             f"source: {sel.get('source')}"] + [f"  {r}" for r in sel.get("reason_codes", [])[:6]]
    render_stand_overlay(ctx, cands, cand, f"Stand ({args.cmd})", notes).save(args.out / "overlay_stand.png")

    print(f"selection: {sel['status']} source={sel.get('source')} candidate={sel['candidate_id']} "
          f"reasons={sel.get('reason_codes')}")
    if "jev" in sel:
        jj = sel["jev"]
        print(f"jev: transport={jj.get('transport')} called={jj.get('called')} "
              f"fallback={jj.get('fallback_reason')} skip={jj.get('skip_reason')}")
    if args.cmd == "auto":
        cs = decision["candidate_summary"]
        print(f"candidates: generated={cs['generated']} eligible={cs['eligible']} "
              f"reasons={cs['rejection_reason_counts']}")
    for k, p in written.items():
        print(f"wrote {k}: {p}")
    print(f"wrote overlay: {args.out / 'overlay_stand.png'}")
    return 0 if sel["status"] in ("selected", "exported_for_connection_test") else 1


if __name__ == "__main__":
    sys.exit(main())
