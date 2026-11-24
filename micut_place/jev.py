"""TypeSafe Jev Choice 어댑터.

공식 HTTP API (docs.typesafe.ai quickstart, 2026-11-02 확인):
  POST https://api.typesafe.ai/v1/systemone, Authorization: Bearer $TYPESAFE_API_KEY
  body {"state", "model", "questions": {qid: {"type": "choice", "instructions", "criteria": {option: desc}}}}
  응답 {"model", "answers": {qid: {"type": "choice", "choice", "probabilities", "confidence"}}, "usage"}
Choice 선택지 최대 255개.

전송 원칙: 선택지 키는 불투명 키(A, B, ...)다. 후보 ID(좌표가 들어 있음)·raw 3D 좌표·사진은 보내지 않는다.
Jev 확률·confidence 는 구도 선호의 신호일 뿐, 접촉·충돌 안전성의 증거로 쓰지 않는다.
"""
from __future__ import annotations

import json
import math
import os
import socket
import string
import time
import urllib.error
from pathlib import Path
import urllib.request
from dataclasses import asdict, dataclass
from typing import Callable

from .select import RANK_VERSION

QUESTION_ID = "stand_position"
MAX_CHOICE_OPTIONS = 255
API_KEY_ENV = "TYPESAFE_API_KEY"
# 환경 변수가 없을 때 읽는 기본 키 파일 (저장소 밖). 내용 = 키 한 줄
DEFAULT_KEY_FILE = Path.home() / ".typesafe" / "api_key"
DOTENV_FILE = Path(__file__).resolve().parents[1] / ".env"  # 저장소 루트. 커밋 금지

INSTRUCTIONS = ("Pick the standing position with the best photo composition for a 1.58 m standing character "
                "facing the camera: prefer the full body most likely visible, less covering of the main objects "
                "(table, sofa), and more margin to the image edges. Use only the information given; "
                "unknown items are unknown, not safe.")


@dataclass
class JevConfig:
    model: str = "jev-latest"
    endpoint: str = "https://api.typesafe.ai/v1/systemone"
    timeout_s: float = 20.0
    retries: int = 0
    min_confidence: float | None = None   # 평가 전에는 기본값 없음 (임계값 미확정)
    max_options: int = 8


class JevError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


Transport = Callable[[dict, JevConfig], dict]


def http_transport(api_key: str) -> Transport:
    def send(payload: dict, cfg: JevConfig) -> dict:
        req = urllib.request.Request(cfg.endpoint, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Authorization": f"Bearer {api_key}",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=cfg.timeout_s) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            raise JevError(f"HTTP_{e.code}", e.reason or "")
        except (socket.timeout, TimeoutError):
            raise JevError("TIMEOUT", f"> {cfg.timeout_s}s")
        except urllib.error.URLError as e:
            if isinstance(e.reason, (socket.timeout, TimeoutError)):
                raise JevError("TIMEOUT", f"> {cfg.timeout_s}s")
            raise JevError("NETWORK_ERROR", str(e.reason))
        try:
            return json.loads(body)
        except ValueError:
            raise JevError("MALFORMED_RESPONSE", "JSON 아님")
    return send


def option_keys(n: int) -> list[str]:
    letters = string.ascii_uppercase
    keys = list(letters) + [a + b for a in letters for b in letters]
    return keys[:n]


def summarize(c: dict) -> str:
    """후보를 구별하는 요약. 좌표·후보 ID 를 넣지 않는다."""
    ch = c["checks"]
    scr = ch.get("screen", {})
    parts = [f"anchor screen position: {scr.get('anchor_u_bin', 'unknown')}"]
    if "framing_mesh" in ch:
        fb = ch["framing_mesh"]
        parts.append(f"framing (exact character mesh projection): {fb['status'].replace('_', ' ')}")
        what = "character"
    else:
        fb = ch["framing_box"]
        parts.append(f"framing (conservative appearance box): {fb['status'].replace('_', ' ')}")
        what = "box"
    if "margins_px" in fb:
        m = fb["margins_px"]
        parts.append(f"{what} margin to image edges px (negative = beyond edge): left {m['left']:.0f}, "
                     f"right {m['right']:.0f}, top {m['top']:.0f}, bottom {m['bottom']:.0f}")
    if "visible_vertex_fraction" in fb:
        parts.append(f"character visible inside image: {fb['visible_vertex_fraction'] * 100:.0f}% of points, "
                     f"head {fb['head_visible_fraction'] * 100:.0f}%")
    ov = scr.get("box_overlap_2d")
    if ov:
        parts.append("2D overlap of box with " + ", ".join(f"{k} {v * 100:.0f}%" for k, v in ov.items()))
    vis = ch.get("visibility")
    if vis:
        fr = vis["fractions"]
        hb = ", ".join(f"{k} {v}" for k, v in sorted(vis["hidden_by"].items(), key=lambda kv: -kv[1])) or "none"
        parts.append(f"character surface points hidden behind nearer real objects: {fr['hidden'] * 100:.0f}% "
                     f"(by {hb} points); head hidden {vis['head_hidden_fraction'] * 100:.0f}%")
    elif "occluder_fraction_lower_bound" in scr:
        parts.append(f"box area hidden by nearer objects: at least {scr['occluder_fraction_lower_bound'] * 100:.0f}%")
    o = ch["observed_obstacles"]
    pre = ">= " if o.get("nearest_gap_is_lower_bound") else ""
    parts.append(f"horizontal gap to nearest raised obstacle: {pre}{o['nearest_obstacle_gap_m']:.2f} m")
    g = ch["support"].get("nearest_suspicious_gap_m")
    pre = ">= " if ch["support"].get("nearest_gap_is_lower_bound") else ""
    parts.append(f"gap from feet to table base / unclassified ground: {'unknown' if g is None else f'{pre}{g:.2f} m'}")
    if vis:
        uk = ch["unobserved_collision"]["unknown_vertex_fraction"]
        if uk:
            parts.append(f"character points off-image or without photo depth: {uk * 100:.0f}%")
    else:
        parts.append("hidden-space collision: unknown; body collision: not checked")
    return "; ".join(parts)


def build_payload(state: str, options: dict[str, str], cfg: JevConfig, instructions: str = INSTRUCTIONS,
                  qid: str = QUESTION_ID) -> dict:
    return {"state": state, "model": cfg.model,
            "questions": {qid: {"type": "choice", "instructions": instructions, "criteria": options}}}


def parse_choice(resp, keys: list[str], qid: str = QUESTION_ID) -> dict:
    """응답 형식·ID·수치를 검증한다. 문제가 있으면 JevError."""
    if not isinstance(resp, dict) or not isinstance(resp.get("answers"), dict):
        raise JevError("MALFORMED_RESPONSE", "answers 없음")
    ans = resp["answers"].get(qid)
    if not isinstance(ans, dict) or ans.get("type", "choice") != "choice":
        raise JevError("MALFORMED_RESPONSE", f"answers.{qid} choice 없음")
    choice = ans.get("choice")
    if not isinstance(choice, str):
        raise JevError("MALFORMED_RESPONSE", "choice 가 문자열이 아님")
    if choice not in keys:
        raise JevError("UNKNOWN_CHOICE", f"{choice!r} 는 보낸 선택지가 아님")
    conf = ans.get("confidence")
    if isinstance(conf, bool) or not isinstance(conf, (int, float)) or not math.isfinite(conf) or not 0 <= conf <= 1:
        raise JevError("MALFORMED_RESPONSE", f"confidence={conf!r}")
    probs = ans.get("probabilities")
    if probs is not None:
        if (not isinstance(probs, dict) or set(probs) - set(keys)
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                       or not 0 <= v <= 1 for v in probs.values())
                or abs(sum(probs.values()) - 1) > 1e-3):
            raise JevError("MALFORMED_RESPONSE", "probabilities 형식 오류")
    return {"choice": choice, "confidence": float(conf), "probabilities": probs,
            "model": resp.get("model"), "usage": resp.get("usage")}


def choose(ranked: list[dict], state: str, cfg: JevConfig, transport: Transport | None,
           transport_kind: str, summarize_fn: Callable[[dict], str] | None = None,
           instructions: str = INSTRUCTIONS, qid: str = QUESTION_ID, rank_version: str = RANK_VERSION) -> dict:
    """ranked: 규칙 순위로 정렬된 eligible 후보. 반환: 선택 결과와 기록.

    선택지 집합 = ranked 상위 max_options 개. 폴백도 같은 집합의 규칙 1순위를 고른다.
    """
    rec: dict = {"config": {k: v for k, v in asdict(cfg).items()}, "transport": transport_kind,
                 "rank_version": rank_version}
    if not ranked:
        return {"status": "no_valid_candidate", "reason_codes": ["NO_VALID_CANDIDATE"], "source": None,
                "candidate": None, "jev": {**rec, "called": False, "skip_reason": "NO_VALID_CANDIDATE"}}
    n = min(cfg.max_options, MAX_CHOICE_OPTIONS, len(ranked))
    options = ranked[:n]
    rec["options_sent"] = n
    rec["options_truncated"] = len(ranked) - n
    if len(ranked) > n:
        rec["truncation_rule"] = f"규칙 순위 상위 {n}개만 전송 ({rank_version})"

    def result(source, cand, reasons, **extra):
        return {"status": "selected", "source": source, "candidate": cand, "reason_codes": reasons,
                "jev": {**rec, **extra}}

    if n == 1:
        return result("rule", options[0], [], called=False, skip_reason="SINGLE_CANDIDATE")
    if transport is None:
        return result("rule_fallback", options[0], ["NO_API_KEY"], called=False,
                      fallback_reason="NO_API_KEY", fallback_rule=rank_version)

    keys = option_keys(n)
    key_map = dict(zip(keys, options))
    summ = summarize_fn or summarize
    payload = build_payload(state, {k: summ(c) for k, c in key_map.items()}, cfg, instructions, qid)
    rec["request"] = payload
    rec["key_to_candidate_id"] = {k: c["id"] for k, c in key_map.items()}
    err, resp, t0 = None, None, time.monotonic()
    for attempt in range(cfg.retries + 1):
        try:
            resp = transport(payload, cfg)
            err = None
            break
        except JevError as e:
            err = e
        except Exception as e:  # 어댑터 예외도 폴백 대상
            err = JevError("TRANSPORT_ERROR", f"{type(e).__name__}: {e}")
    rec["latency_s"] = round(time.monotonic() - t0, 3)
    rec["attempts"] = attempt + 1
    rec["called"] = True
    if err is None:
        rec["response"] = resp
        try:
            parsed = parse_choice(resp, keys, qid)
        except JevError as e:
            err = e
    if err is not None:
        return result("rule_fallback", options[0], [err.code], fallback_reason=err.code,
                      fallback_detail=str(err), fallback_rule=rank_version)
    rec["answer"] = parsed
    if cfg.min_confidence is not None and parsed["confidence"] < cfg.min_confidence:
        return result("rule_fallback", options[0], ["LOW_CONFIDENCE"], fallback_reason="LOW_CONFIDENCE",
                      fallback_rule=rank_version)
    chosen = key_map[parsed["choice"]]
    # 사후 확인: Jev 선택은 코드가 검사한 eligible 집합 안의 원본 후보로만 매핑된다
    if chosen["status"] != "eligible":
        return result("rule_fallback", options[0], ["POST_CHECK_FAILED"], fallback_reason="POST_CHECK_FAILED",
                      fallback_rule=rank_version)
    rec["rule_choice_same_set"] = options[0]["id"]
    rec["note"] = "Jev 확률·confidence 는 구도 선호 신호이며 접촉·충돌 안전성 근거가 아님"
    return result("jev", chosen, [])


def read_dotenv(path: Path) -> dict[str, str]:
    """KEY=VALUE 줄만 읽는 최소 .env 파서 (주석·빈 줄 무시, 따옴표 제거). 값을 출력하지 않는다."""
    out = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        out[k] = v.strip().strip("'\"")
    return out


def load_api_key(key_file: str | Path | None = None) -> tuple[str | None, str]:
    """키와 출처(기록용, 키 자체는 기록하지 않음).
    우선순위: 환경 변수 > --jev-key-file > 저장소 루트 .env > 기본 키 파일."""
    key = os.environ.get(API_KEY_ENV, "").strip()
    if key:
        return key, f"env:{API_KEY_ENV}"
    if not key_file:
        key = read_dotenv(DOTENV_FILE).get(API_KEY_ENV, "").strip()
        if key:
            return key, ".env"
    path = Path(key_file) if key_file else DEFAULT_KEY_FILE
    if path.is_file():
        key = path.read_text(encoding="utf-8-sig").strip()
        if key:
            return key, "file" if key_file else "default_key_file"
    elif key_file:
        raise JevError("NO_API_KEY", f"키 파일 없음: {path}")
    return None, "none"


def transport_from_env(cfg: JevConfig, key_file: str | Path | None = None) -> tuple[Transport | None, str]:
    key, source = load_api_key(key_file)
    return (http_transport(key), f"http ({source})") if key else (None, "none")


PING_QUESTION = "connection_check"


def ping(cfg: JevConfig, transport: Transport) -> dict:
    """실제 API 연결·인증·응답 형식 확인. 장면 데이터를 보내지 않는 고정 합성 질문이며 배치 결정이 아니다."""
    payload = {"state": "Connectivity test. Two abstract labels; no scene information.", "model": cfg.model,
               "questions": {PING_QUESTION: {"type": "choice",
                                             "instructions": "Pick the option that describes a number greater than 10.",
                                             "criteria": {"A": "the number 3", "B": "the number 42"}}}}
    t0 = time.monotonic()
    rec = {"request": payload, "called": True}
    try:
        resp = transport(payload, cfg)
    except JevError as e:
        return {**rec, "ok": False, "error": e.code, "detail": str(e), "latency_s": round(time.monotonic() - t0, 3)}
    rec.update(latency_s=round(time.monotonic() - t0, 3), response=resp)
    try:
        parsed = parse_choice(resp, ["A", "B"], PING_QUESTION)
    except JevError as e:
        return {**rec, "ok": False, "error": e.code, "detail": str(e)}
    return {**rec, "ok": True, "answer": parsed, "expected": "B", "matches_expected": parsed["choice"] == "B"}
