"""CLI.

예)
  python -m micut_inspect --input-dir data --out out/sample1 --pick 384,900 --pick 695,461
  python -m micut_inspect --input-dir data --out out/sample1 --show
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .overlay import render_candidates, render_objects
from .query import candidate_summary, query_pixel
from .scene import InputError, load_scene


def _parse_pick(s: str) -> tuple[int, int]:
    try:
        u, v = (int(x) for x in s.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(f"--pick 는 정수 픽셀 인덱스 'u,v' 형식: {s!r}")
    return u, v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="micut_inspect", description="미컷 기하 산출물 분석·시각화")
    ap.add_argument("--input-dir", required=True, type=Path)
    ap.add_argument("--image", type=Path, help="이미지 경로 명시 (기본: JSON image.file, 없으면 image.jpg)")
    ap.add_argument("--out", required=True, type=Path, help="출력 폴더 (입력 폴더와 달라야 함)")
    ap.add_argument("--pick", action="append", type=_parse_pick, default=[],
                    help="질의할 픽셀 인덱스 u,v (u=열, v=행). 여러 번 지정 가능")
    ap.add_argument("--show", action="store_true", help="대화형 창 열기 (클릭으로 선택)")
    args = ap.parse_args(argv)

    if args.out.resolve() == args.input_dir.resolve():
        ap.error("--out 은 입력 폴더와 달라야 합니다 (원본 보호)")

    try:
        scene = load_scene(args.input_dir, args.image)
    except InputError as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 2

    for iss in scene.issues:
        print(f"{iss.level.upper():7s} {iss.code}: {iss.message}")

    picks = [query_pixel(scene, u, v) for u, v in args.pick]
    args.out.mkdir(parents=True, exist_ok=True)
    render_objects(scene, picks).save(args.out / "overlay_objects.png")
    render_candidates(scene, picks).save(args.out / "overlay_candidates.png")

    report = {
        "input_dir": str(args.input_dir),
        "image_path": str(scene.image_path),
        "size_wh": list(scene.size),
        "camera": vars(scene.K),
        "issues": [vars(i) for i in scene.issues],
        "objects": [{"id": i, "label": o["label"], "score": o.get("score"),
                     "mask_area_px_actual": int((scene.objects_mask == i).sum()),
                     "mask_area_px_json": o.get("mask_area_px")} for i, o in sorted(scene.objects.items())],
        "candidates": candidate_summary(scene),
        "picks": picks,
    }
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    for n, q in enumerate(picks, 1):
        print(f"pick #{n}: " + json.dumps(q, ensure_ascii=False))
    print(f"wrote {args.out / 'overlay_objects.png'}, {args.out / 'overlay_candidates.png'}, {args.out / 'report.json'}")

    if args.show:
        from .viewer import Viewer
        Viewer(scene, args.out / "picks.json", picks).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
