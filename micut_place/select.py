"""결정적 규칙 순위 (Jev 폴백·비교 기준선).

필수 조건을 통과한 eligible 후보만 받는다. 순위 키(앞이 우선):
1. 화면 판정: 메시 모드면 정점 투영(in_frame), 아니면 외형 상자 (guaranteed_in_frame < possibly_cropped)
   (잘림 허용 정책일 때 cropped 는 마지막 단계)
2. 화면 안 정점 비율 (클수록, 1% 단위. 상자 모드는 1)
   화면 밖 초과 px (작을수록)
3. 높은 장애물까지 수평 여유 (클수록, cm 반올림)
4. 바닥 높이 의심 점(받침·미분류)까지 여유 (클수록, cm 반올림)
5. 메시 모드: 실제 물체 뒤에 가려진 정점 비율 (작을수록, 5% 단위). 상자 모드는 0
6. 기준점의 화면 가로 중심 거리 (작을수록, px 반올림)
7. 후보 ID 사전순 (최종 동점 해소)
"""
from __future__ import annotations

RANK_VERSION = "stand_rank_v0.2"
_TIER = {"in_frame": 0, "guaranteed_in_frame": 0, "possibly_cropped": 1, "cropped": 2}


def rank_key(c: dict, image_width: int):
    fb = c["checks"].get("framing_mesh", c["checks"]["framing_box"])
    vis = c["checks"].get("visibility")
    hidden = round(vis["fractions"]["hidden"] * 20) / 20 if vis else 0.0
    obst = c["checks"]["observed_obstacles"]["nearest_obstacle_gap_m"]
    susp = c["checks"]["support"].get("nearest_suspicious_gap_m")
    u = c.get("anchor_image_coord", [image_width / 2])[0]
    return (_TIER.get(fb["status"], 9),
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
