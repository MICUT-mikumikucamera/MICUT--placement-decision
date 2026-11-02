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


def _apply_render_reports(cands: dict, reports: list) -> dict:
    out = {}
    for cid, path in reports:
        if cid not in cands:
            raise SystemExit(f"--render-report: 후보 {cid} 없음")
        rep = load_render_report(path)
        c = cands[cid]
        cmp = compare_with_render(c, rep)
        c["checks"]["render_framing"] = {"status": "in_frame" if rep["fully_in_frame"] else "cropped",
                                         "source": rep["path"], "comparison": cmp}
        if not rep["fully_in_frame"] and "OUT_OF_FRAME" not in c["reasons"]:
            c["reasons"] = sorted(set(c["reasons"]) | {"OUT_OF_FRAME"})
            c["status"] = "rejected"
        out[cid] = cmp
    return out


def _mock_transport(path: Path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))

    def send(payload, cfg):
        if isinstance(data, dict) and "__raise__" in data:
            raise J.JevError(data["__raise__"], "mock")
        return data
    return send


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
        render_cmp = _apply_render_reports({cand["id"]: cand}, args.render_report)
        if cand["status"] == "eligible":
            sel = {"status": "selected", "source": "manual", "reason_codes": []}
        elif args.connection_test and not (set(cand["reasons"]) & _NOT_A_FLOOR_POINT):
            sel = {"status": "exported_for_connection_test", "source": "manual", "reason_codes": cand["reasons"],
                   "note": "배치 검사 실패 위치. 렌더 연결 확인용이며 유효 배치로 쓰지 않음"}
        else:
            sel = {"status": "rejected", "source": "manual", "reason_codes": cand["reasons"]}
        highlight = cand
    else:
        cands = grid_candidates(ctx)
        by_id = {x["id"]: x for x in cands}
        render_cmp = _apply_render_reports(by_id, args.render_report)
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
