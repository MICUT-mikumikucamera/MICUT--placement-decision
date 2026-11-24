"""combo 해시 규칙(제안, micut_place/combo_hash.py)의 테스트 벡터를 만든다.

  python tools/gen_combo_hash_vectors.py            # tests/fixtures/combo_hash_vectors.json 갱신

입력 조합은 포즈 쪽 라이브러리 사본(human/data/presets_v060.json)의 COL_V 와, 있으면 프리셋 저장소 사본
(presets/combos/COL_V.json, v0.6.5)이다. 생성 후에는 파일만으로 테스트가 돌아가도록 텍스트를 그대로 담는다.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from micut_place import combo_hash as CH  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "combo_hash_vectors.json"


def main() -> int:
    v060 = json.loads((ROOT / "human" / "data" / "presets_v060.json").read_text(encoding="utf-8"))["combos"]["COL_V"]
    vecs = []

    def add(name, text, note, same_as=None):
        h = CH.combo_sha256_from_text(text)
        vecs.append({"name": name, "note": note, "json_text": text,
                     "expected_canonical": CH.combo_canonical(json.loads(text.lstrip("﻿"))),
                     "expected_sha256": h, "same_hash_as": same_as})

    base_text = json.dumps(v060, ensure_ascii=False, indent=2)
    add("base_pretty", base_text, "포즈 쪽 v0.6.0 COL_V, 들여쓰기 2칸")
    no_meta = {k: v060[k] for k in reversed(list(v060)) if k != "meta"}
    add("reordered_minified_no_meta", json.dumps(no_meta, ensure_ascii=False, separators=(",", ":")),
        "키 순서 반대·공백 없음·meta 없음 → 같은 해시", "base_pretty")
    add("bom_crlf", "﻿" + base_text.replace("\n", "\r\n"), "UTF-8 BOM + CRLF 줄바꿈 → 같은 해시", "base_pretty")
    extra = copy.deepcopy(v060)
    extra["camera"] = {"view": "front", "position": [0, 0.95, 4]}
    extra["reference"] = {"title": "x"}
    extra["meta"]["status"] = "다른 검수 상태"
    add("camera_reference_meta_changed", json.dumps(extra, ensure_ascii=False, indent=4),
        "camera·reference 추가, meta 변경 → 같은 해시(제외 키)", "base_pretty")
    esc = json.dumps(v060, ensure_ascii=True)
    add("ascii_escaped", esc, "비ASCII 를 \\uXXXX 로 쓴 텍스트 → 같은 해시", "base_pretty")
    num_a = ('{"schema":"micut-pose-combo/0.6","base":{"id":"B01","params":{}},'
             '"arms":{"right":{"id":"A03","params":{"up":-0.050,"side":1.0e-1,"elbow":-2.0E1}}},'
             '"fingers":{"right":{"id":"H05","params":{"vSpread":2.80e1}}}}')
    num_b = ('{"fingers":{"right":{"params":{"vSpread":28},"id":"H05"}},"schema":"micut-pose-combo/0.6",'
             '"arms":{"right":{"params":{"elbow":-20,"side":0.1,"up":-0.05},"id":"A03"}},'
             '"base":{"params":{},"id":"B01"}}')
    add("numbers_written_differently", num_a, "-0.050, 1.0e-1, -2.0E1, 2.80e1 표기")
    add("numbers_plain", num_b, "같은 값을 -0.05, 0.1, -20, 28 로 표기 → 같은 해시", "numbers_written_differently")
    changed = json.loads(num_b)
    changed["fingers"]["right"]["params"]["vSpread"] = 28.5
    add("value_changed", json.dumps(changed), "vSpread 28 → 28.5 → 다른 해시")
    side = json.loads(num_b)
    side["arms"] = {"left": side["arms"]["right"]}
    add("side_changed", json.dumps(side), "오른팔 → 왼팔 → 다른 해시")
    dflt = json.loads(num_b)
    dflt["torso"] = {"T06": 0}
    add("explicit_default_added", json.dumps(dflt),
        "기본값(T06=0)을 직접 적음 → 다른 해시 (한계: 같은 포즈여도 미검증으로 처리됨)")
    add("number_forms", '{"schema":"micut-pose-combo/0.6","base":{"id":"B01","params":{"a":1e-7,"b":1.5e21,'
        '"c":123456789012,"d":-0.0,"e":0.000001,"f":1e21,"g":100}}}',
        "ECMAScript 숫자 표기 확인: 1e-7, 1.5e+21, 123456789012, -0→0, 0.000001, 1e+21, 100")
    v065 = ROOT / "presets" / "combos" / "COL_V.json"
    if v065.is_file():
        add("v065_COL_V", v065.read_text(encoding="utf-8"),
            "프리셋 저장소 v0.6.5 COL_V (base B02 등 변경) → v0.6.0 과 다른 해시")
    doc = {"rule": CH.RULE, "excluded_top_level": list(CH.EXCLUDED_TOP_LEVEL),
           "note": "제안 규칙의 테스트 벡터. 규칙이 합의되면 이 파일도 다시 만든다.", "vectors": vecs}
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for v in vecs:
        print(f"{v['expected_sha256'][:16]}  {v['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
