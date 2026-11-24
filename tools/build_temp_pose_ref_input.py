"""(실험·임시 연결) pose_ref 가 붙은 포즈 후보 파일을 만든다. 실제 포즈 단계 출력이 아니다.

배경: 포즈 담당은 combo 변환기(micut-presets/tools/combo-to-pose)를 호출해 후보에 pose_ref 를 붙일 예정이지만,
이 작업 환경에는 변환기가 없고 chair2 포즈 후보(data/chair2_v5_pose, 라이브러리 0.6.0)에도 pose_ref 가 없다.
그래서 프리셋 저장소 사본(presets/, 0.6.5)의 실제 작업창 export 항목(baked/poses.json)을 pose_ref 파일로,
그 항목을 만든 저장 조합(combos/<ID>.json)을 후보 combo 로 쓴다.

- 후보 combo 는 원본 후보(0.6.0)의 combo 가 아니라 0.6.5 저장 조합으로 **교체**한다. 원본 combo 와 해시가 다르면
  (B01→B02 등) 기록한다. 원본 combo 에 0.6.5 pose_ref 를 붙이면 base 가 달라 배치가 POSE_REF_BASE_MISMATCH 로 거른다.
- pose_id 는 포즈 쪽이 정하지 않아 **임시 ID** 를 만든다. 규칙: `tmp_<combo_ref>_v<버전 숫자>` (예: tmp_COL_V_v065).
  등록 포즈 ID(poses/)와 겹치지 않는다. 이 규칙은 제안이 아니라 이 실험의 임시 규칙이다.
- pose_ref 경로는 출력 pose_candidates.json 기준 상대 경로(`pose_ref/<ID>.json`).
- 변환 성공 여부·ik_supported 는 변환기가 없어 만들지 않는다(필드 없음). --mark 로 시험용 값을 넣을 수 있다.

  python tools/build_temp_pose_ref_input.py --source data/chair2_v5_pose/pose_candidates.json \
      --presets presets --combo-ref COL_V --combo-ref COL_MIKU --out out/mid_chair2/input
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from micut_place import combo_hash as CH  # noqa: E402

TEMP_POSE_ID_RULE = "tmp_<combo_ref>_v<preset version digits> (이 실험의 임시 규칙, 미합의)"


def _subset(a, b) -> bool:
    if isinstance(a, dict):
        return isinstance(b, dict) and all(_subset(v, b.get(k)) for k, v in a.items())
    return a == b


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, type=Path, help="원본 포즈 후보 (micut.pose_candidates/0.2)")
    ap.add_argument("--presets", required=True, type=Path, help="micut-presets 사본 (VERSION, baked/, combos/)")
    ap.add_argument("--combo-ref", action="append", required=True)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    src = json.loads(a.source.read_text(encoding="utf-8-sig"))
    version = (a.presets / "VERSION").read_text(encoding="utf-8").strip()
    baked_bytes = (a.presets / "baked" / "poses.json").read_bytes()
    baked = json.loads(baked_bytes)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "pose_ref").mkdir(exist_ok=True)
    by_ref = {c.get("combo_ref"): c for c in src["candidates"]}
    cands, links = [], []
    for ref in a.combo_ref:
        if ref not in baked:
            raise SystemExit(f"{ref}: baked/poses.json 에 없음")
        combo = json.loads((a.presets / "combos" / f"{ref}.json").read_text(encoding="utf-8"))
        entry = baked[ref]
        bc = entry.get("combo") or {}
        # baked combo 는 저장 조합에 기본값(왼손 A12·H02, legs, camera 등)을 채운 확장형이라 해시가 다르다.
        # 저장 조합의 지정 필드(meta 제외)가 baked 에 같은 값으로 모두 있는지만 확인한다(기본값 의미는 미검증).
        diff = [k for k in combo if k != "meta" and not _subset(combo[k], bc.get(k))]
        if diff:
            raise SystemExit(f"{ref}: combos/{ref}.json 필드 {diff} 가 baked 항목 combo 와 다름")
        body = json.dumps(entry, ensure_ascii=False).encode("utf-8")
        f = a.out / "pose_ref" / f"{ref}.json"
        f.write_bytes(body)
        pid = f"tmp_{ref}_v{version.replace('.', '')}"
        orig = by_ref.get(ref)
        c = copy.deepcopy(orig) if orig else {"candidate_id": f"t_{ref}", "source": "preset", "relation": None,
                                               "combo_ref": ref, "requires": {"environment": ["floor"]},
                                               "score": 0.4, "reason": "temp"}
        c["combo"] = combo
        c["pose_ref"] = f"pose_ref/{ref}.json"
        c["pose_id"] = pid
        cands.append(c)
        links.append({"candidate_id": c["candidate_id"], "combo_ref": ref, "pose_id": pid,
                      "pose_id_origin": "temporary (this script)", "pose_ref": c["pose_ref"],
                      "pose_ref_sha256": sha(body), "pose_ref_from": f"{a.presets}/baked/poses.json[{ref}]",
                      "combo_from": f"{a.presets}/combos/{ref}.json",
                      "original_candidate_found": orig is not None,
                      "original_combo_sha256": CH.combo_sha256(orig["combo"]) if orig else None,
                      "combo_sha256_used": CH.combo_sha256(combo),
                      "baked_combo_sha256": CH.combo_sha256(bc),
                      "combo_vs_baked": "saved combo fields (meta 제외) ⊆ baked combo; baked 는 기본값을 채운 확장형",
                      "combo_replaced": bool(orig) and CH.combo_sha256(orig["combo"]) != CH.combo_sha256(combo)})
    doc = copy.deepcopy(src)
    doc["preset_library_version"] = version
    doc["candidates"] = cands
    doc["_temporary_link"] = {
        "note": "실험용 구성 입력. 실제 포즈 단계(combo-to-pose) 출력이 아니다",
        "source_pose_candidates": {"path": str(a.source), "sha256": sha(a.source.read_bytes()),
                                   "preset_library_version": src.get("preset_library_version")},
        "presets": {"path": str(a.presets), "version": version, "baked_poses_sha256": sha(baked_bytes)},
        "pose_id_rule": TEMP_POSE_ID_RULE, "pose_ref_base": "이 pose_candidates.json 이 있는 폴더",
        "converter": "not run (micut-presets/tools/combo-to-pose 없음). ik_supported·변환 상태 필드 없음",
        "links": links}
    (a.out / "pose_candidates.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    for x in links:
        print(f"{x['candidate_id']} {x['combo_ref']} -> {x['pose_id']} combo_replaced={x['combo_replaced']}")
    print(f"wrote {a.out / 'pose_candidates.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
