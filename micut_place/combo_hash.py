"""포즈 조합(micut-pose-combo/0.6) 해시 — 제안 규칙, 팀 합의 전.

목적: 포즈 후보의 `combo` 와 등록 포즈(poses/<ID>.json)가 같은 조합에서 만들어졌는지 확인한다.
해시가 없거나 다르면 같은 포즈로 보지 않는다. 이름(combo_ref)이 같은 것만으로는 판단하지 않는다.

규칙 (RULE, 제안):
1. 대상: 저장된 형태의 조합 객체(부분 조합). presets/combos/<ID>.json, 포즈 후보의 `combo` 와 같은 형태.
   작업창이 기본값까지 펼친 baked 쪽 `combo` 는 대상이 아니다.
2. 최상위에서 제외: `meta`(ID·이름·검수 상태·메모), `camera`·`reference`(제작 참고용, 관절 계산에 안 쓰임).
   나머지 키는 모두 포함한다(`schema` 포함). 하위 객체는 제외하지 않는다.
3. 정규 JSON (RFC 8785 JCS 와 같은 방식):
   - 객체 키는 UTF-16 코드 단위 순으로 정렬, 공백·들여쓰기 없음, 구분자 `,` `:`.
   - 문자열은 JSON 이스케이프(`"` `\\` 와 제어 문자만), 그 밖의 문자는 UTF-8 그대로.
   - 숫자는 ECMAScript Number→문자열 규칙: 1.0 → 1, 0.10 → 0.1, 1e-7 → 1e-7, -0 → 0. NaN·Infinity 거부.
   - 정수는 ±2^53 이내만. bool·null 그대로.
4. 해시: 정규 JSON 을 UTF-8 로 인코딩한 바이트의 SHA-256, 소문자 16진수 64자.

한계: 기본값을 생략한 조합과 기본값을 직접 적은 조합은 같은 포즈여도 해시가 다르다(→ 미검증 처리, 안전한 쪽).
"""
from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal

RULE = "micut.combo_canon/0.1 (proposal, not agreed)"
EXCLUDED_TOP_LEVEL = ("meta", "camera", "reference")
MAX_SAFE_INT = 2 ** 53


class CanonError(ValueError):
    pass


def es_number(x) -> str:
    """ECMAScript Number::toString 과 같은 표기 (JSON.stringify 숫자 표기)."""
    if isinstance(x, bool):
        raise CanonError("bool 은 숫자가 아님")
    if isinstance(x, int):
        if abs(x) > MAX_SAFE_INT:
            raise CanonError(f"정수 {x} 가 ±2^53 범위 밖")
        return str(x)
    if not isinstance(x, float) or not math.isfinite(x):
        raise CanonError(f"유한한 숫자가 아님: {x!r}")
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    t = Decimal(repr(abs(x))).as_tuple()  # repr = 왕복 가능한 최단 자릿수
    digits = "".join(map(str, t.digits)).rstrip("0") or "0"
    n = len(t.digits) + t.exponent  # 값 = 0.digits × 10^n
    k = len(digits)
    if k <= n <= 21:
        s = digits + "0" * (n - k)
    elif 0 < n <= 21:
        s = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        s = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        s = (digits if k == 1 else digits[0] + "." + digits[1:]) + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return sign + s


def _string(s: str) -> str:
    try:
        s.encode("utf-8")
    except UnicodeEncodeError as e:
        raise CanonError(f"UTF-8 로 인코딩할 수 없는 문자열(짝 없는 서로게이트): {e}") from None
    return json.dumps(s, ensure_ascii=False)


def canonical_json(v) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, str):
        return _string(v)
    if isinstance(v, (int, float)):
        return es_number(v)
    if isinstance(v, (list, tuple)):
        return "[" + ",".join(canonical_json(x) for x in v) + "]"
    if isinstance(v, dict):
        if not all(isinstance(k, str) for k in v):
            raise CanonError("객체 키는 문자열이어야 함")
        enc = {k: _string(k) for k in v}  # 키도 먼저 검사 (짝 없는 서로게이트 거부)
        keys = sorted(v, key=lambda k: k.encode("utf-16-be"))
        return "{" + ",".join(enc[k] + ":" + canonical_json(v[k]) for k in keys) + "}"
    raise CanonError(f"JSON 값이 아님: {type(v).__name__}")


def hash_input(combo: dict) -> dict:
    if not isinstance(combo, dict):
        raise CanonError("combo 는 객체여야 함")
    return {k: v for k, v in combo.items() if k not in EXCLUDED_TOP_LEVEL}


def combo_canonical(combo: dict) -> str:
    return canonical_json(hash_input(combo))


def combo_sha256(combo: dict) -> str:
    return hashlib.sha256(combo_canonical(combo).encode("utf-8")).hexdigest()


def combo_sha256_from_text(text: str) -> str:
    """JSON 텍스트(BOM 허용)에서 바로 계산. 들여쓰기·키 순서·숫자 표기는 결과에 영향 없음."""
    return combo_sha256(json.loads(text.lstrip("﻿")))
