"""포즈 후보 확인 그림: 조합(micut-pose-combo/0.6)을 막대 인형으로 그림. 실제 미쿠 렌더가 아니라 손·팔꿈치 위치 확인용.

사용:
  .venv\\Scripts\\python preview.py out\\<이름>      # pose_candidates.json → pose_candidates_check.jpg (사진 옆에 후보들)
  .venv\\Scripts\\python preview.py --presets       # 팔 프리셋 13종 기본 위치 → docs/arm_presets.jpg
그림마다 왼쪽 = 정면(미쿠가 이쪽을 봄, 미쿠 왼팔이 화면 오른쪽), 오른쪽 = 옆모습(미쿠가 오른쪽을 봄).
주황 = 미쿠 왼팔, 하늘색 = 오른팔. 몸 치수는 근사(data/miku_body.json). 몸통 숙임·고개·손목·손가락 모양은 안 그리고 글자로만 표시.
"""
import argparse, json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from candidates import BODY, LIB, elbow_axis

W, H, PX = 300, 380, 170.0          # 그림 한 칸 크기, 1m당 픽셀
FRONT_X, SIDE_X, FLOOR_Y = 95, 222, 350
LEFT_C, RIGHT_C, BODY_C = (255, 150, 40), (40, 190, 255), (90, 90, 90)
SEAT_PAD = 0.08                      # 앉았을 때 좌석 면 ~ 엉덩이 관절 높이 (그림용)
try:
    FONT = ImageFont.truetype("malgun.ttf", 13)   # 한글 (Windows)
except OSError:
    FONT = ImageFont.load_default()


def arm_specs(combo):
    """조합 → {side: (팔 프리셋 ID, params)}. 협동 세트는 세트의 팔, 아무것도 없으면 A01."""
    arms = {s: (v["id"], v.get("params", {})) for s, v in combo.get("arms", {}).items()}
    if "coop" in combo:
        la, ra = LIB["coop"][combo["coop"]["id"]]["arms"]
        if ra is None:   # 한 손 세트: side >= 0이면 왼손 (MV05 = side 1 + 오른팔 따로, COL_CHEEK = side -1)
            arms.setdefault("left" if combo["coop"].get("params", {}).get("side", 1) >= 0 else "right", (la, {}))
        else:
            arms.setdefault("left", (la, {}))
            arms.setdefault("right", (ra, {}))
    return {s: arms.get(s, ("A01", {})) for s in ("left", "right")}


def skeleton(combo):
    """조합 → 관절 위치(미쿠 기준 m: x = 미쿠 왼쪽, y 위, z 앞)."""
    base = LIB["bases"][combo["base"]["id"]]
    seat = None
    if "seat" in base["environment"]:
        c = next((c for c in base["controls"] if c["key"] == "seatHeight"), None)
        seat = combo["base"].get("params", {}).get("seatHeight", c["default"] if c else 0.45)
    drop = BODY["hip_joint_y"] - (seat + SEAT_PAD) if seat is not None else 0.0
    y = lambda key: BODY[key] - drop
    J = {"head": np.array([0, y("head_center_y"), 0]), "neck": np.array([0, y("shoulder_y"), 0]),
         "pelvis": np.array([0, y("hip_joint_y"), 0]), "seat": seat}
    anchors = {"head": np.array([0, y("head_anchor_y"), 0]), "chest": np.array([0, y("chest_anchor_y"), 0]),
               "hips": np.array([0, y("hips_anchor_y"), 0])}
    thigh = BODY["hip_joint_y"] - BODY["knee_y"]
    for side, sg in (("left", 1), ("right", -1)):
        hip = np.array([sg * BODY["hip_half_width"], y("hip_joint_y"), 0])
        knee = hip + ([0, 0, thigh] if seat is not None else [0, -thigh, 0])
        J[f"{side}_leg"] = [hip, knee, np.array([knee[0], max(knee[1] - (BODY["knee_y"] - BODY["ankle_y"]), BODY["ankle_y"]), knee[2]])]
        sh = np.array([sg * BODY["shoulder_half_width"], y("shoulder_y"), 0])
        pid, prm = arm_specs(combo)[side]
        a = LIB["arms"][pid]
        o = np.array(a["offset"]) + [prm.get("side", 0), prm.get("up", 0), prm.get("fwd", 0)]
        target = (sh if a["anchor"] == "shoulder" else anchors[a["anchor"]]) + o * [sg, 1, 1]
        coop = LIB["coop"].get(combo.get("coop", {}).get("id"), {})
        if side not in combo.get("arms", {}) and coop.get("arms", [None, None])[1]:   # 양손 세트: 두 손을 간격만큼 가운데로 모음(관계 풀이 근사)
            gap = combo["coop"].get("params", {}).get("gap", next((c["default"] for c in coop["controls"] if c["key"] == "gap"), 0.04))
            target[0] = sg * gap / 2
            if "handsInFrontOfPelvis" in coop.get("relation", {}):
                target[2] = np.mean(coop["relation"]["handsInFrontOfPelvis"])
        v = (target - sh) * (1 + prm.get("reach", 0))             # reach = 어깨에서 손까지를 늘리고 줄임
        d = np.linalg.norm(v)
        if d > BODY["arm_length"] * 0.999:                        # 팔 길이를 넘으면 당김(엔진의 자동 당김과 같은 처리)
            v, d = v / d * BODY["arm_length"] * 0.999, BODY["arm_length"] * 0.999
        up, fore = BODY["upper_arm"], BODY["arm_length"] - BODY["upper_arm"]
        along = (up ** 2 - fore ** 2 + d ** 2) / (2 * d)
        vh, u, sign = elbow_axis(v, np.array(a["pole"], float) * [sg, 1, 1], sg)   # 팔꿈치 기본 방향 + elbow 각도만큼 회전
        th = np.radians(prm.get("elbow", 0)) * sign
        u = u * np.cos(th) + np.cross(vh, u) * np.sin(th)
        J[f"{side}_arm"] = [sh, sh + vh * along + u * np.sqrt(max(up ** 2 - along ** 2, 0)), sh + v]
    # 몸통 옆 기울임(T07, + = 미쿠 왼쪽): 골반을 중심으로 상체 전체를 돌림. 팔은 가슴 기준이라 같이 돎
    t7 = np.radians(combo.get("torso", {}).get("T07", 0))
    rot = lambda p: J["pelvis"] + np.array([[np.cos(t7), np.sin(t7), 0], [-np.sin(t7), np.cos(t7), 0], [0, 0, 1]]) @ (p - J["pelvis"])
    J["neck"], J["head"] = rot(J["neck"]), rot(J["head"])
    for side in ("left", "right"):
        J[f"{side}_arm"] = [rot(p) for p in J[f"{side}_arm"]]
    # 고개: 정면 그림에 정수리 방향 선(N02 + 몸통 기울임)과 코 점(N01 좌우, N03 상하)으로 표시
    n = combo.get("head", {})
    roll, r = t7 + np.radians(n.get("N02", 0)), BODY["head_radius"]
    J["crown"] = J["head"] + r * 1.25 * np.array([np.sin(roll), np.cos(roll), 0])
    J["nose"] = J["head"] + r * np.array([np.sin(np.radians(n.get("N01", 0))), np.sin(np.radians(n.get("N03", 0))) - 0.15, 0])
    return J


def panel(combo, lines):
    """조합 1개 → 그림 한 칸. lines = 아래에 쓸 글자 줄."""
    img = Image.new("RGB", (W, H), (250, 250, 250))
    dr = ImageDraw.Draw(img)
    J = skeleton(combo)
    views = [(FRONT_X, 0), (SIDE_X, 2)]                            # (화면 중심 x, 가로축으로 쓸 좌표)
    px = lambda p, cx, ax: (cx + p[ax] * PX, FLOOR_Y - p[1] * PX)
    for cx, ax in views:
        dr.line([cx - 70, FLOOR_Y, cx + 70, FLOOR_Y], fill=(190, 190, 190), width=1)
        if J["seat"] is not None and ax == 2:
            dr.line([cx - 45, FLOOR_Y - J["seat"] * PX, cx + 25, FLOOR_Y - J["seat"] * PX], fill=(150, 110, 70), width=3)
        dr.line([px(J["neck"], cx, ax), px(J["pelvis"], cx, ax)], fill=BODY_C, width=5)
        hx, hy = px(J["head"], cx, ax)
        r = BODY["head_radius"] * PX
        dr.ellipse([hx - r, hy - r, hx + r, hy + r], outline=BODY_C, width=3)
        if ax == 0:
            dr.line([px(J["head"], cx, ax), px(J["crown"], cx, ax)], fill=BODY_C, width=2)
            nx, ny = px(J["nose"], cx, ax)
            dr.ellipse([nx - 3, ny - 3, nx + 3, ny + 3], fill=BODY_C)
        for side, col in (("right", RIGHT_C), ("left", LEFT_C)):   # 왼팔을 나중에(위에) 그림
            dr.line([px(p, cx, ax) for p in J[f"{side}_leg"]], fill=BODY_C, width=4)
            pts = [px(p, cx, ax) for p in J[f"{side}_arm"]]
            dr.line(pts, fill=col, width=4)
            dr.ellipse([pts[2][0] - 5, pts[2][1] - 5, pts[2][0] + 5, pts[2][1] + 5], fill=col)
    for i, t in enumerate(lines):
        dr.text((4, 3 + 15 * i), t, fill=(20, 20, 20), font=FONT)
    return img


def describe(c):
    """후보 → 글자 줄: 번호·점수·출처, 팔, 손가락·표정."""
    combo = c["combo"]
    arms = arm_specs(combo)
    fingers = combo.get("fingers", {})
    hand = lambda s: fingers[s]["id"] if s in fingers else "-"
    return [f"{c['candidate_id']}  {c['score']:.2f}  {c['source']}  {c.get('combo_ref') or ''}",
            combo["meta"].get("name", ""),
            f"L {arms['left'][0]}/{hand('left')}  R {arms['right'][0]}/{hand('right')}  {combo.get('coop', {}).get('id', '')}",
            f"{combo['base']['id']}  {combo['expression']['id']}  {combo.get('torso', '')} {combo.get('head', '')}".replace("'", "")]


def sheet(panels, cols=None):
    cols = cols or len(panels)
    rows = -(-len(panels) // cols)
    w = panels[0].width if panels else W
    out = Image.new("RGB", (w * cols, H * rows), (255, 255, 255))
    for i, p in enumerate(panels):
        out.paste(p, (w * (i % cols), H * (i // cols)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir", nargs="?", help="pose.py·candidates.py 결과 폴더")
    ap.add_argument("--presets", action="store_true", help="팔 프리셋 13종 그림을 docs/arm_presets.jpg로")
    a = ap.parse_args()
    if a.presets:
        panels = [panel({"base": {"id": "B01"}, "arms": {"left": {"id": pid, "params": {}}}},
                        [f"{pid}  {p['name']}", f"기준점 {p['anchor']}  {p['offset']}", f"용도: {p['usage']}"])
                  for pid, p in LIB["arms"].items()]
        sheet(panels, 5).save(Path(__file__).parent / "docs" / "arm_presets.jpg", quality=90)
        return
    print(f"저장: {write_check(a.out_dir)}")


def write_check(out_dir):
    """결과 폴더의 사진(pose_check.jpg) 옆에 후보들을 나란히 → pose_candidates_check.jpg. 반환 = 저장 경로."""
    d = Path(out_dir)
    cands = json.loads((d / "pose_candidates.json").read_text(encoding="utf-8"))["candidates"]
    panels = [panel(c["combo"], describe(c)) for c in cands]
    photo = Image.open(d / "pose_check.jpg") if (d / "pose_check.jpg").exists() else Image.new("RGB", (W, H), (230, 230, 230))  # 사람 없는 사진
    photo = photo.resize((round(photo.width * H / photo.height), H))
    out = Image.new("RGB", (photo.width + W * len(panels), H), (255, 255, 255))
    out.paste(photo, (0, 0))
    if panels:
        out.paste(sheet(panels), (photo.width, 0))
    out.save(d / "pose_candidates_check.jpg", quality=90)
    return d / "pose_candidates_check.jpg"


if __name__ == "__main__":
    main()
