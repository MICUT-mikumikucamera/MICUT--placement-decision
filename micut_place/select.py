"""결정적 규칙 순위 (Jev 폴백·비교 기준선).

필수 조건을 통과한 eligible 후보만 받는다. 순위 키(앞이 우선):
1. 공통 화면 판정(framing.py) 단계: 전신 프레임 안(full_body) < 조건을 만족한 부분 잘림(partial).
   렌더 보고서로 확정된 판정(render_framing)이 있으면 그것, 없으면 예측(framing_policy)
2. 화면 안 정점 비율 (클수록, 1% 단위. 상자 모드는 1)
   화면 밖 초과 px (작을수록)
3. 높은 장애물까지 수평 여유 (클수록, cm 반올림)
4. 바닥 높이 의심 점(받침·미분류)까지 여유 (클수록, cm 반올림)
5. 메시 모드: 실제 물체 뒤에 가려진 정점 비율 (작을수록, 5% 단위). 상자 모드는 0
6. 기준점의 화면 가로 중심 거리 (작을수록, px 반올림)
7. 후보 ID 사전순 (최종 동점 해소)
"""
from __future__ import annotations

from . import framing as FR

RANK_VERSION = "stand_rank_v0.3"


def framing_effective(checks: dict) -> dict | None:
    """렌더 보고서 판정이 있으면 그것, 없으면 렌더 전 예측."""
    rf = checks.get("render_framing") or {}
    return rf if "verdict" in rf else checks.get("framing_policy")


def rank_key(c: dict, image_width: int):
    fb = c["checks"].get("framing_mesh", c["checks"]["framing_box"])
    vis = c["checks"].get("visibility")
    hidden = round(vis["fractions"]["hidden"] * 20) / 20 if vis else 0.0
    obst = c["checks"]["observed_obstacles"]["nearest_obstacle_gap_m"]
    susp = c["checks"]["support"].get("nearest_suspicious_gap_m")
    u = c.get("anchor_image_coord", [image_width / 2])[0]
    return (FR.tier_rank(framing_effective(c["checks"])),
            -round(fb.get("visible_vertex_fraction", 1.0), 2),
            round(fb.get("overflow_px", 1e9), 1),
            -round(min(obst, 99.0), 2),
            -round(min(susp if susp is not None else 99.0, 99.0), 2),
            hidden,
            round(abs(u - image_width / 2)),
            c["id"])


def rank(eligible: list[dict], image_width: int) -> list[dict]:
    bad = [c["id"] for c in eligible if c["status"] != "eligible"]
    if bad:
        raise ValueError(f"rejected 후보는 순위에 넣을 수 없음: {bad}")
    return sorted(eligible, key=lambda c: rank_key(c, image_width))
