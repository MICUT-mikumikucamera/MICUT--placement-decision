"""미쿠 포즈 후보 생성: 사람 관측(pose.py 결과) + 장면(기하 spatial_info.json) → pose_candidates.json

사용:
  .venv\\Scripts\\python candidates.py out\\<이름>                  # 사람 따라하기 + 저장 조합 (장면 정보 없으면 바닥 서기 가정)
  .venv\\Scripts\\python candidates.py out\\<이름> --geo <기하 폴더>  # 좌석 높이에 맞는 앉기 후보 추가
  옵션: --solo(사람 무시) --mirror(거울처럼 좌우 반전) --person p1(여러 명일 때) --tags sea,night(장면 태그 수동 추가)
코드 읽는 순서: generate() → GENERATORS의 함수들 → from_human() → fit_arm(). 고치는 절차는 docs/dev_guide.md
포즈 표현은 프리셋 라이브러리 v0.6.0 조합 형식(micut-pose-combo/0.6). 위치는 넣지 않음(배치 담당).
형식 설명: docs/pose_json.md
"""
import argparse, json
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
LIB = json.loads((HERE / "data" / "presets_v060.json").read_text(encoding="utf-8"))
SONGS = json.loads((HERE / "data" / "song_poses.json").read_text(encoding="utf-8"))
COMPOSE = json.loads((HERE / "data" / "compose_rules.json").read_text(encoding="utf-8"))   # 단독샷 부품 조합 규칙
MAX_CANDIDATES = 5
MIN_VIS = 0.5          # pose.py FEET_MIN_VIS와 같은 기준
BODY = {k: v["value"] for k, v in json.loads((HERE / "data" / "miku_body.json").read_text(encoding="utf-8")).items() if isinstance(v, dict)}
MIKU_ARM_M = BODY["arm_length"]  # 미쿠 치수는 전부 근사(data/miku_body.json에 값마다 근거)
ARM_PER_TORSO = 1.1    # 사람 팔 길이(어깨~손목) ÷ 몸통 길이(어깨 중점~엉덩이 중점). 내 사진에서 편 팔 0.54~0.56 / 몸통 0.49~0.50
NOT_OBSERVABLE = {"A02"}  # 뒤로 빼기: 손이 몸 뒤면 가려져 관측이 안 됨. 깊이 잡음으로 내린 팔이 A02로 잡혀서 따라하기에서 제외
HANDS_TOGETHER_M = 0.13   # 두 손목 사이(미쿠 크기 m)가 이 이하면 두 손을 모은 자세. C04·C05의 양손 간격 상한(0.10~0.12)보다 조금 넉넉히
ANGLE_MIN_DEG = 5        # 몸통·고개 각도가 이보다 작으면 안 옮김(측정 잡음)
ELBOW_MIN_BEND = 0.03   # 팔꿈치가 어깨–손 직선에서 이만큼(m, 미쿠 크기)도 안 벗어나면 편 팔 → 팔꿈치 방향을 정할 수 없음
CONTACT_MAX_RES = 0.03  # 접촉 프리셋(A05·A07·A12)을 쓰는 조건: 조절 후 남는 차이가 이 이하(m)
HEAD_DROP = 0.08       # 머리 기준점 = 양 귀 중점에서 이만큼(m) 아래. A07(턱 아래) 손목이 기준점보다 3.8cm 아래인 데서 추정
DEPTH_WEIGHT = 0.3     # 프리셋을 고를 때 "관측 손이 프리셋보다 더 앞"인 차이에 곱하는 값 (MediaPipe 깊이가 가장 부정확)
HAPPY_BIG = 0.7        # 웃음 점수가 이 이상이면 E11(활짝 웃음), 아니면 E01(미소)
SIT_KNEE_DEG = 130     # 양 무릎 각도가 이보다 작으면 사람이 앉아 있다고 봄
ARM = {"left": (11, 13, 15), "right": (12, 14, 16)}  # 어깨, 팔꿈치, 손목
FINGERS = {"Victory": "H05", "Open_Palm": "H02", "Closed_Fist": "H04", None: "H01"}
EXPRESSION = {"surprised": "E06"}  # happy는 점수로 E01/E11, angry·sad는 대응 프리셋이 없어 E00
# 관측한 손동작과 어울리는 저장 조합(따라하기 후보 뒤에 붙임)
RELATED = {"Victory": ["COL_V", "COL_GYARU"], "heart": ["COL_HEART", "COL_HALF"], "Open_Palm": ["COL_WAVE"]}
# 사람과 똑같지 않게, 짝이 되는 포즈(회의 11/13 "분신술 같지 않게"). 임시 표 → 팀과 채울 것
PAIR = {"Victory": ["COL_HALF", "COL_WAVE"], "heart": ["COL_V"], "Open_Palm": ["COL_V", "COL_MIKU"]}
DEFAULT_PRESETS = ["COL_V", "COL_WAVE", "COL_HEART", "COL_MIKU", "COL_CHEEK"]  # 단독샷 기본 순서(임시)


# ---------- 장면 ----------

def load_scene(geo_dir, tags):
    """기하 결과 → 후보 생성에 쓰는 것만. 기하가 없으면 바닥이 있다고 가정."""
    if not geo_dir:
        return {"source": "assumed_floor", "floor": True, "seats": [], "walls": [], "tags": tags}
    info = json.loads((Path(geo_dir) / "spatial_info.json").read_text(encoding="utf-8"))
    cand = info.get("candidates") or {}
    # 테이블 상판도 좌석 후보로 나옴(기하 v5 문서) → 제외
    seats = [{"id": s["id"], "height_m": s["height_m"]} for s in cand.get("seats", []) if s.get("on_object") != "table"]
    walls = [s["id"] for s in info.get("surfaces") or [] if s.get("kind") == "wall"]   # 기댈 수 있는 벽 면 (기하 v3부터)
    return {"source": info.get("schema_version", "geometry.v1"),
            "floor": bool(info.get("ground_plane")) and cand.get("floor") is not None, "seats": seats, "walls": walls, "tags": tags}


def bases_for(scene):
    """장면에서 쓸 수 있는 기본 자세 목록: [(base_id, requires)]. 서기 먼저."""
    out = []
    if scene["floor"]:
        out.append(("B01", {"environment": LIB["bases"]["B01"]["environment"]}))
    for bid in ("B05", "B07"):
        b = LIB["bases"][bid]
        if "floor" in b["environment"] and not scene["floor"]:
            continue
        c = next(c for c in b["controls"] if c["key"] == "seatHeight")
        ids = [s["id"] for s in scene["seats"] if c["min"] <= s["height_m"] <= c["max"]]
        if ids:
            out.append((bid, {"environment": b["environment"], "seat_height_m": [c["min"], c["max"]], "seat_ids": ids}))
    return out


def requires_of(combo):
    req = {"environment": LIB["bases"][combo["base"]["id"]]["environment"]}
    if combo.get("wall"):
        req["wall"] = True
    return req


# ---------- 사람 관측 → 조합 ----------

def body_frame(P):
    """MediaPipe 상대 3D(x 오른쪽, y 아래, z 멀어짐) → 몸통 기준 축 (왼쪽, 위, 앞). 라이브러리 convention과 같은 방향."""
    sh, hip = (P[11] + P[12]) / 2, (P[23] + P[24]) / 2
    up = (sh - hip) / np.linalg.norm(sh - hip)
    left = P[11] - P[12]
    left = left - (left @ up) * up
    left /= np.linalg.norm(left)
    return np.array([left, up, np.cross(left, up)]), sh, hip


def miku_scale(P):
    """사람 → 미쿠 크기 배율. 몸통 길이 기준 하나만 씀. 팔 길이로 맞추면 안 됨: MediaPipe가 잰 팔 길이는 0.26~0.56m로
    흔들려서(카메라 쪽으로 뻗거나 인식이 흔들릴 때) 굽힌 팔이 옆으로 쭉 편 팔로 부풀려짐(손 흔드는 사진 실측).
    몸통 기준이면 화면에서 보이는 손 위치가 그대로 유지됨."""
    _, sh_mid, hip_mid = body_frame(P)
    return MIKU_ARM_M / (ARM_PER_TORSO * np.linalg.norm(sh_mid - hip_mid))


def elbow_axis(v, pole, out=1):
    """팔꿈치 방향 계산의 공통 부분(candidates·preview가 같이 씀). v = 어깨→손, pole = 프리셋의 팔꿈치 기본 방향.
    반환: (v 단위벡터, v에 수직인 기본 팔꿈치 방향, 부호). elbow 파라미터 = 기본 방향에서 v 둘레로 돈 각도이고,
    + = 바깥/위쪽(라이브러리 설명 '바깥/위 ↔ 안쪽/아래')으로 가정. out = 바깥이 +x면 1, -x면 -1."""
    vh = v / np.linalg.norm(v)
    u = pole - (pole @ vh) * vh
    u /= np.linalg.norm(u) + 1e-12
    return vh, u, (1.0 if np.cross(vh, u) @ [out, 1, 0] >= 0 else -1.0)


def fit_arm(P, side, gesture=None, elbow_ok=True):
    """사람 한쪽 팔 → 가장 가까운 팔 프리셋 + 파라미터. 반환 (preset_id, params, residual_m)."""
    F, sh_mid, hip_mid = body_frame(P)
    s, e, w = ARM[side]
    k = miku_scale(P)
    # 가슴·엉덩이 기준점은 미쿠 몸에서 어깨 중점 아래로 얼마인지(data/miku_body.json)로 잡음. 팔은 어깨에 달려 있어서
    # 손 높이는 어깨에서 재야 맞음. 사람 엉덩이 관절을 그대로 쓰면 미쿠 몸통이 팔에 비해 길어서 허리 손(A12)이 안 맞음
    drop = lambda key: (BODY["shoulder_y"] - BODY[key]) / k * F[1]
    anchors = {"shoulder": P[s], "chest": sh_mid - drop("chest_anchor_y"), "hips": sh_mid - drop("hips_anchor_y"),
               "head": (P[7] + P[8]) / 2 - HEAD_DROP * F[1]}
    best = None
    for pid, a in LIB["arms"].items():
        if pid in NOT_OBSERVABLE:
            continue
        if gesture == "Victory" and a["contact"]:
            continue  # 볼콕·꽃받침·허리 얹기는 손이 몸에 닿는 자세 → 브이 손에는 안 씀 (얼굴 옆 브이가 볼콕 A05로 잡혔음)
        t = F @ (P[w] - anchors[a["anchor"]]) * k   # [왼쪽, 위, 앞]
        if side == "right":
            t[0] = -t[0]                         # → [바깥, 위, 앞]
        o = np.array(a["offset"], float)
        rng = {c["key"]: (c["min"], c["max"]) for c in a["controls"]}
        keys = ("side", "up", "fwd")
        lo, hi = [rng[q][0] for q in keys], [rng[q][1] for q in keys]
        r, p = 0.0, np.clip(t - o, lo, hi)
        if a["anchor"] == "shoulder":
            # reach = 목표를 (1+reach)배. 어깨 기준 프리셋의 저장 조합에서만 확인된 식이라 그때만 사용.
            # 방향을 범위 안에서 맞춘 뒤 남은 길이 차이를 reach로 → 방향이 범위에 걸려도 팔이 펴진 정도는 관측과 같게
            for _ in range(3):
                r = float(np.clip(np.linalg.norm(t) / np.linalg.norm(o + p) - 1, *rng["reach"]))
                p = np.clip(t / (1 + r) - o, lo, hi)
        miss = t - (o + p) * (1 + r)
        res = float(np.linalg.norm(miss))
        # 접촉 프리셋은 손이 정확히 그 자리에 있을 때만. 범위가 좁아서 근처 손을 억지로 끌어오면 전혀 다른 자세가 됨
        # (가슴 앞에 모은 손이 A12 허리 얹기로 잡혔음)
        if a["contact"] and res > CONTACT_MAX_RES:
            continue
        # 고르는 기준 = 조절 전 기본 손 위치까지의 거리. 조절 후 오차로 고르면 범위 넓은 프리셋이 뭐든 가져감.
        # 앞뒤 차이는 방향에 따라 다르게 반영: MediaPipe는 얼굴 근처 손을 실제보다 앞으로 재는 편이라
        # "관측이 프리셋보다 더 앞"은 조금만(DEPTH_WEIGHT), "프리셋이 관측보다 더 앞"은 그대로 반영.
        # (앞으로 뻗는 A10·A13이 얼굴 옆 브이와 머리 위로 든 팔을 가져가던 문제. 관측 앞뒤 -0.01인데 A13 기본은 0.32)
        d = t - o
        d[2] *= DEPTH_WEIGHT if d[2] > 0 else 1.0
        cost = float(np.linalg.norm(d))
        if best is None or cost < best[0]:
            best = (cost, pid, a, rng, p, r, res)
    _, pid, a, rng, p, r, res = best
    params = {"up": round(float(p[1]), 3), "side": round(float(p[0]), 3), "fwd": round(float(p[2]), 3)}
    if abs(r) >= 0.005:
        params["reach"] = round(r, 2)
    if elbow_ok:
        # 팔꿈치 방향: 관측 팔꿈치가 프리셋 기본 방향에서 어깨→손 축 둘레로 얼마나 돌았는지
        flip = [-1, 1, 1] if side == "right" else [1, 1, 1]
        vh, u, sign = elbow_axis(F @ (P[w] - P[s]) * flip, np.array(a["pole"], float))
        el = F @ (P[e] - P[s]) * flip
        el = el - (el @ vh) * vh
        if np.linalg.norm(el) * k >= ELBOW_MIN_BEND:
            deg = np.degrees(np.arctan2(np.cross(vh, u) @ el, u @ el)) * sign
            params["elbow"] = int(round(float(np.clip(deg, *rng["elbow"]))))
    return pid, params, res


def is_sitting(P, vis):
    def knee(h, k, a):
        u, v = P[h] - P[k], P[a] - P[k]
        return np.degrees(np.arccos(np.clip(u @ v / (np.linalg.norm(u) * np.linalg.norm(v)), -1, 1)))
    if min(vis[i] for i in (23, 24, 25, 26, 27, 28)) < MIN_VIS:
        return False
    return bool(knee(23, 25, 27) < SIT_KNEE_DEG and knee(24, 26, 28) < SIT_KNEE_DEG)


def limits(part, pid):
    c = LIB[part][pid]["control"]
    return c["min"], c["max"]


def hands_together(P):
    """두 손을 모은 자세면 협동 세트(가슴 앞 C04 / 골반 앞 C05) 조합 조각, 아니면 None.
    팔을 한쪽씩 따로 맞추면 모은 손이 양옆으로 벌어져 나와서 세트로 표현함."""
    F, sh_mid, _ = body_frame(P)
    k = miku_scale(P)
    gap = float(np.linalg.norm(P[15] - P[16])) * k
    hand_y = BODY["shoulder_y"] - float(F[1] @ (sh_mid - (P[15] + P[16]) / 2)) * k   # 미쿠 몸에서의 손 높이
    if gap > HANDS_TOGETHER_M or hand_y >= BODY["shoulder_y"]:   # 머리 위로 모은 손(머리 위 하트 등)은 해당 세트가 없어 팔을 따로 맞춤
        return None
    y04 = BODY["chest_anchor_y"] + LIB["arms"]["A08"]["offset"][1]   # 두 세트의 기본 손 높이 중 가까운 쪽
    y05 = BODY["shoulder_y"] + LIB["arms"]["A01"]["offset"][1]
    cid = "C05" if hand_y < (y04 + y05) / 2 else "C04"
    lo, hi = next((c["min"], c["max"]) for c in LIB["coop"][cid]["controls"] if c["key"] == "gap")
    return {"coop": {"id": cid, "params": {"gap": round(float(np.clip(gap, lo, hi)), 3)}}}


def posture_of(P, face, mirror):
    """몸통 옆 기울임(T07)·고개(N01~N03) 조합 조각. 화면에서 보이는 모습 기준(미쿠가 카메라를 본다고 가정):
    화면 오른쪽 = 미쿠 왼쪽 = +. 몸통 앞뒤 숙임(T06)은 MediaPipe 깊이에 좌우돼서 안 옮김.
    부호(+ = 왼쪽, N03 + = 위)는 라이브러리 dirs 순서로 가정한 것 → 엔진에서 확인 필요."""
    posture, m = {}, (-1 if mirror else 1)
    up = body_frame(P)[0][1]
    lean = float(np.degrees(np.arctan2(up[0], -up[1]))) * m
    lean = float(np.clip(lean, *limits("torso", "T07"))) if abs(lean) >= ANGLE_MIN_DEG else 0.0
    if lean:
        posture["torso"] = {"T07": int(round(lean))}
    hd = face.get("head_deg")
    if hd:
        head = {"N01": hd["yaw"] * m, "N02": hd["roll"] * m - lean, "N03": hd["pitch"]}   # 고개 기울임은 몸통 기울임을 뺀 나머지
        head = {k: int(round(float(np.clip(v, *limits("head", k))))) for k, v in head.items() if abs(v) >= ANGLE_MIN_DEG}
        if head:
            posture["head"] = head
    return posture


def from_human(user, scene, mirror):
    """사람 따라하기 후보: 상체(팔·손·표정)는 관측, 큰 자세(하체)는 장면."""
    if user is None:
        return []
    P = np.array([j["mp_world"] for j in user["joints"]])
    vis = [j["visibility"] for j in user["joints"]]
    src = {"left": "right", "right": "left"} if mirror else {"left": "left", "right": "right"}  # 미쿠 쪽 → 사람 쪽
    hands, face = user["hands"], user["face"]

    upper = {"arms": {}, "wrists": {}, "fingers": {}}
    observed, fidelity, preserve, names, residuals = {}, {}, [], [], []
    for side in ("left", "right"):
        h = src[side]
        s_, e_, w_ = ARM[h]
        if min(vis[s_], vis[w_]) < MIN_VIS:  # 손 위치는 어깨·손목으로 정해짐. 팔꿈치만 가려진 팔(화면 밖 팔꿈치 등)은 따라함
            upper["arms"][side] = {"id": "A01", "params": {}}
            upper["fingers"][side] = {"id": "H01", "params": {}}
            observed[f"{side}_arm"] = "default_low_visibility"
            continue
        g = hands[h]["gesture"]
        pid, params, res = fit_arm(P, h, g, vis[e_] >= MIN_VIS)
        upper["arms"][side] = {"id": pid, "params": params}
        upper["fingers"][side] = {"id": FINGERS[g], "params": {}}
        observed[f"{side}_arm"] = "copied"
        fidelity[f"{side}_arm_residual_m"] = round(res, 3)
        residuals.append(res)
        if g == "Victory":
            upper["wrists"][side] = {"id": "W01", "params": {"faceCamera": 1}}
            preserve.append({"side": side, "part": "fingers", "gesture": "peace"})
        if g:
            names.append(f"{'왼손' if side == 'left' else '오른손'} {g}")
    seen = [hands[src[s]]["gesture"] for s in ("left", "right")]
    hint = next((RELATED[g][0] for g in ("Victory", "Open_Palm") if g in seen), None)
    together = hands_together(P) if all(v == "copied" for v in observed.values()) and not any(seen) else None
    if together:
        upper = together
        observed = {"left_arm": "coop", "right_arm": "coop"}
        fidelity, residuals = {}, []
        preserve, names = [{"side": "both", "part": "coop", "gesture": "hands_together"}], ["두 손 모음"]
    if hands["two_hand_heart"]:  # 양손 관계가 핵심 → 협동 세트가 양팔·손을 소유
        upper = {"coop": {"id": "C01", "params": {}}}
        observed = {"left_arm": "coop", "right_arm": "coop"}
        fidelity, residuals = {}, []
        preserve, names, hint = [{"side": "both", "part": "coop", "gesture": "heart"}], ["양손 하트"], "COL_HEART"
    if "wrists" in upper and not upper["wrists"]:
        del upper["wrists"]

    posture = posture_of(P, face, mirror)
    happy = (face.get("scores") or {}).get("happy", 0)
    expr = ("E11" if happy >= HAPPY_BIG else "E01") if face["preset"] == "happy" else EXPRESSION.get(face["preset"], "E00")
    sitting = is_sitting(P, vis)
    score0 = (0.9 - min(0.3, 2 * float(np.mean(residuals)) if residuals else 0.0)
              - 0.1 * sum(v == "default_low_visibility" for v in observed.values()))

    out = []
    for bid, req in bases_for(scene):
        seated = bid != "B01"
        base_name = LIB["bases"][bid]["name"]
        combo = {"schema": "micut-pose-combo/0.6", "base": {"id": bid, "params": {}}, **posture, **upper,
                 "gaze": {"target": "camera"}, "expression": {"id": expr},
                 "meta": {"id": "", "name": "따라하기: " + (", ".join(names) or "팔 자세") + (f" + {base_name}" if seated else "")}}
        out.append({"source": "human", "relation": "same", "combo": combo, "requires": req, "mirror": mirror, "observed": observed,
                    "fidelity": fidelity, "preserve": preserve, "collection_hint": hint,
                    "score": round(max(score0 - (0.0 if seated == sitting else 0.1), 0.1), 2),
                    "reason": f"사람 관측 상체 + {base_name}" + (" (사람도 앉아 있음)" if seated and sitting else "")})
    return out


# ---------- 저장 조합 ----------

def preset_candidate(cid, scene, score, reason):
    """저장 조합 1개 → 후보. 장면에서 못 쓰면 None."""
    combo = LIB["combos"][cid]
    req = requires_of(combo)
    if "floor" in req["environment"] and not scene["floor"]:
        return None
    if "seat" in req["environment"] or not req["environment"]:
        return None  # 저장 조합의 앉기·공중 자세는 배치가 받을 수 있는지 확인된 뒤 연결 (docs/todo.md)
    if req.get("wall"):
        if not scene["walls"]:
            return None
        req["surface_ids"] = scene["walls"]   # 기댈 수 있는 벽 면 후보. 어느 벽에 어떻게 붙일지는 배치
    keep = {k: v for k, v in combo.items() if k not in ("camera", "reference")}  # 제작용 카메라·참고 이미지는 제외
    coop = combo.get("coop", {}).get("id")
    return {"source": "preset", "relation": None, "combo_ref": cid, "combo": keep, "requires": req,
            "preserve": [{"side": "both", "part": "coop", "gesture": LIB["coop"][coop]["name"]}] if coop else [],
            "collection_hint": cid if cid.startswith("COL_") else None, "score": score, "reason": reason}


def from_presets(user, scene, mirror):
    """저장 조합 후보. 사람이 있으면 관측한 손동작과 같은 포즈(same), 짝이 되는 다른 포즈(pair), 그다음 기본 목록."""
    seen = []
    if user:
        h = user["hands"]
        seen = (["heart"] if h["two_hand_heart"] else []) + [g for g in (h["left"]["gesture"], h["right"]["gesture"]) if g]
    plan = [(c, "same", 0.6, "관측한 손동작과 같은 저장 조합") for g in seen for c in RELATED.get(g, [])]
    plan += [(c, "pair", 0.55, "관측한 손동작과 짝이 되는 다른 포즈") for g in seen for c in PAIR.get(g, [])]
    plan += [(c, None, 0.4, "저장 조합(기본 목록)") for c in DEFAULT_PRESETS]
    out, used = [], set()
    for cid, relation, score, reason in plan:
        c = None if cid in used else preset_candidate(cid, scene, score, reason)
        if c:
            used.add(cid)
            out.append({**c, "relation": relation})
    return out


def from_song(user, scene, mirror):
    """노래 상징 포즈: 장면 태그와 겹치는 곡의 저장 조합. 태그 표는 data/song_poses.json (초안, 15곡 중 3곡만 채움).
    장면 태그 = scene_tags.py가 기하 결과에서 붙인 것(seat·wall·indoor) + --tags로 수동 추가한 것."""
    out = []
    for cid, song in SONGS["songs"].items():
        hit = sorted(set(song["tags"]) & set(scene["tags"]))
        if hit:
            c = preset_candidate(cid, scene, 0.7, f"장면 태그 {hit} ↔ 노래 '{song['title']}'")
            if c:
                out.append({**c, "source": "song"})
    return out


def from_scene(user, scene, mirror):
    """단독샷 부품 조합: 손짓 × 서는 자세 × 분위기(표정·고개). 규칙 표 = data/compose_rules.json.
    장면 태그와 맞는 손짓이 앞으로 오고(태그 점수, 같으면 표 순서), 분위기는 태그로 정함. 같은 입력이면 같은 결과.
    좌석이 있으면 앉을 수 있는 손짓 중 첫 번째를 앉기로도 만듦(requires.seat_ids). 사람이 있으면 만들지 않음(따라하기가 있음)."""
    if user is not None:
        return []
    R = COMPOSE
    tags = set(scene["tags"])
    gain = lambda g: sum(w for t, w in g["tags"].items() if t in tags)
    ranked = sorted(R["gestures"], key=lambda g: -gain(g))       # sorted는 안정 정렬 → 같은 점수는 표 순서
    mood = next(m for m in R["moods"] if m["when"] is None or m["when"] in tags)
    bases = bases_for(scene)
    stand = [(b, r) for b, r in bases if b == "B01"]
    seat = [(b, r) for b, r in bases if b != "B01"]
    plan = []                                                     # (손짓, 기본 자세 dict, requires)
    if seat:
        g = next((g for g in ranked if g.get("seat", True)), None)
        if g:
            plan.append((g, {"id": seat[0][0], "params": {}}, seat[0][1]))
    if stand:
        rest = [g for g in ranked if not any(g is q for q, _, _ in plan)]   # 앉기로 쓴 손짓은 서기에서 빼서 겹치지 않게
        for i, g in enumerate(rest[:R["count"]]):
            st = R["stances"][i % len(R["stances"])]
            plan.append((g, {"id": st["id"], "params": dict(st["params"])}, {"environment": LIB["bases"][st["id"]]["environment"]}))
    out = []
    for rank, (g, base, req) in enumerate(plan[:R["count"]]):
        combo = {"schema": "micut-pose-combo/0.6", "base": base, **json.loads(json.dumps(g["parts"])),
                 "head": dict(g.get("head", mood["head"])), "gaze": {"target": "camera"},
                 "expression": {"id": g.get("expression", mood["expression"])},
                 "meta": {"id": f"compose:{g['id']}", "name": f"조합: {g['name']} + {LIB['bases'][base['id']]['name']}"}}
        hit = sorted(t for t in g["tags"] if t in tags)
        sc = R["score"]
        out.append({"source": "scene", "relation": None, "combo_ref": None, "combo": combo, "requires": req,
                    "preserve": [{"side": "both", "part": "coop", "gesture": LIB["coop"][combo["coop"]["id"]]["name"]}] if "coop" in combo else [],
                    "collection_hint": None,
                    "score": round(sc["base"] + sc["per_tag"] * gain(g) - sc["rank_step"] * rank, 3),
                    "reason": f"부품 조합 '{g['name']}'" + (f", 장면 태그 {hit}" if hit else ", 장면 태그 없음(기본 순서)")})
    return out


GENERATORS = [from_human, from_song, from_scene, from_presets]


def check_ids(combo):
    """조합이 쓰는 ID가 전부 라이브러리에 있는지."""
    assert combo["base"]["id"] in LIB["bases"], combo["base"]
    for part in ("arms", "wrists", "fingers", "legs"):
        for side, v in combo.get(part, {}).items():
            assert side in ("left", "right") and v["id"] in LIB[part], (part, side, v)
    for part in ("torso", "head"):
        assert set(combo.get(part, {})) <= set(LIB[part]), combo[part]
    if "coop" in combo:
        assert combo["coop"]["id"] in LIB["coop"], combo["coop"]
    assert combo["expression"]["id"] in LIB["expressions"] and combo["gaze"]["target"] in LIB["gazeTargets"]


def generate(user, scene, mirror=False, job_id=None, person_id=None):
    """user = 사람 관측(people/pN.json 내용) 또는 None, scene = load_scene 결과 → pose_candidates.json 내용."""
    cands = [c for g in GENERATORS for c in g(user, scene, mirror)] if bases_for(scene) else []
    # 고르기: 종류(출처·관계)마다 최고 1개를 먼저 넣고 남는 자리를 점수순으로 → 따라하기 변형만으로 5개가 차지 않게
    cands = sorted(cands, key=lambda c: -c["score"])   # 같은 점수는 생성기 순서 유지
    first = list({(c["source"], c["relation"]): c for c in reversed(cands)}.values())
    rest = [c for c in cands if not any(c is f for f in first)]
    cands = sorted((sorted(first, key=lambda c: -c["score"]) + rest)[:MAX_CANDIDATES], key=lambda c: -c["score"])
    for i, c in enumerate(cands):
        c = cands[i] = {"candidate_id": f"c{i}", **c}
        if c["source"] == "human":
            c["combo"]["meta"]["id"] = c["candidate_id"]
        check_ids(c["combo"])
    return {"schema_version": "micut.pose_candidates/0.2", "job_id": job_id,
            "preset_library_version": LIB["version"], "model": LIB["model"],
            "person": {"person_id": person_id, "mode": "human"} if user else None,
            "scene": {"source": scene["source"], "tags": scene["tags"]},
            "candidates": cands,
            "failure": None if cands else {"code": "NO_SUPPORT", "message": "서거나 앉을 수 있는 곳을 찾지 못함"}}


def run(out_dir, geo=None, person=None, solo=False, mirror=False, tags=None, job_id=None):
    """pose.py 결과 폴더 → pose_candidates.json 저장. 반환 = 저장한 내용."""
    d = Path(out_dir)
    # 참고 인물: person 지정 > 인물 목록의 추천 인물. 추천 인물이 없으면(사람 없음·전원 대상 아님) 단독샷 후보만
    pid = None if solo else person or json.loads((d / "people.json").read_text(encoding="utf-8"))["recommended_person_id"]
    user = json.loads((d / "people" / f"{pid}.json").read_text(encoding="utf-8")) if pid else None
    import scene_tags
    result = generate(user, load_scene(geo, sorted(set(tags or []) | set(scene_tags.tags_for(d, geo)))), mirror, job_id, pid)
    (d / "pose_candidates.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir", help="pose.py 결과 폴더 (people.json, people/pN.json)")
    ap.add_argument("--geo", help="기하 결과 폴더 (spatial_info.json)")
    ap.add_argument("--person", help="참고 인물 (예: p1). 기본 = people.json의 추천 인물")
    ap.add_argument("--solo", action="store_true", help="사람을 따라 하지 않음")
    ap.add_argument("--mirror", action="store_true", help="거울처럼: 사람 오른팔 → 미쿠 왼팔")
    ap.add_argument("--tags", default="", help="장면 태그 수동 지정 (쉼표 구분, 예: sea,night)")
    ap.add_argument("--job-id")
    a = ap.parse_args()
    result = run(a.out_dir, a.geo, a.person, a.solo, a.mirror, [t for t in a.tags.split(",") if t], a.job_id)
    for c in result["candidates"]:
        arms = {s: f"{v['id']}{v['params']}" for s, v in c["combo"].get("arms", {}).items()}
        print(f"{c['candidate_id']} {c['score']:.2f} {c['source']:6s} {c['combo']['base']['id']} {c.get('combo_ref') or ''} "
              f"{arms or c['combo'].get('coop', '')} {c.get('fidelity') or ''} | {c['reason']}")
    if result["failure"]:
        raise SystemExit(f"후보 없음: {result['failure']}")


if __name__ == "__main__":
    main()
