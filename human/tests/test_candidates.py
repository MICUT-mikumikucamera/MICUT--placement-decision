"""candidates.py 검증. 실행: .venv\\Scripts\\python tests/test_candidates.py
1) 가짜 사람: 손목을 팔 프리셋의 기본 위치에 놓으면 그 프리셋 + 파라미터 0이 나와야 함 (좌우·거울 포함)
2) 손동작·표정 → 손가락·손목·협동 세트·표정 프리셋
3) 장면별 기본 자세: 기하 없음 / 바닥만 / 좌석 있음 / 지지면 없음
4) 출력 구조·ID·정렬·최대 개수, 노래 태그
5) 공개 사진 실제 결과(examples/unsplash_v): 얼굴 옆 브이 → A03
"""
import json
from pathlib import Path

import numpy as np

import sys; sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 저장소 루트의 모듈(pose, candidates …)을 불러옴
import candidates as C

FLOOR = {"source": "test", "floor": True, "seats": [], "walls": [], "tags": []}
ARM_H = C.ARM_PER_TORSO * 0.5          # 가짜 사람 팔 길이 (몸통 0.5m)
K = C.MIKU_ARM_M / ARM_H


def fake_user(arms=None, gestures=None, heart=False, face="neutral", happy=0.0, sit=False, elbow_deg=0, head_deg=None, lean_deg=0):
    """카메라를 보는 가짜 사람. MediaPipe 좌표(x 오른쪽, y 아래, z 멀어짐), 엉덩이 중점 원점.
    arms = {"left": 프리셋 ID, ...}: 그 프리셋 기본 위치에 손목을 둠. 없으면 A01."""
    P = np.zeros((33, 3))
    P[23], P[24] = [0.1, 0, 0], [-0.1, 0, 0]
    P[11], P[12] = [0.18, -0.5, 0], [-0.18, -0.5, 0]
    P[7], P[8] = [0.07, -0.68, 0], [-0.07, -0.68, 0]
    P[25], P[26], P[27], P[28] = [0.1, 0.45, 0], [-0.1, 0.45, 0], [0.1, 0.9, 0], [-0.1, 0.9, 0]
    if sit:  # 허벅지가 카메라 쪽으로
        P[25], P[26], P[27], P[28] = [0.1, 0, -0.45], [-0.1, 0, -0.45], [0.1, 0.45, -0.45], [-0.1, 0.45, -0.45]
    sh_mid, hip_mid = (P[11] + P[12]) / 2, (P[23] + P[24]) / 2
    for side, (s, e, w) in C.ARM.items():
        a = C.LIB["arms"][(arms or {}).get(side, "A01")]
        down = lambda key: np.array([0, (C.BODY["shoulder_y"] - C.BODY[key]) / K, 0])   # y 아래가 +
        origin = {"shoulder": P[s], "chest": sh_mid + down("chest_anchor_y"), "hips": sh_mid + down("hips_anchor_y"),
                  "head": (P[7] + P[8]) / 2 + [0, C.HEAD_DROP, 0]}[a["anchor"]]
        o = np.array(a["offset"]) / K
        P[w] = origin + [o[0] * (1 if side == "left" else -1), -o[1], -o[2]]
        # 팔꿈치: 팔 길이 합이 ARM_H가 되는 점. 프리셋 기본 방향(pole)에서 elbow_deg만큼 돌림
        to_mp = lambda v: np.array([v[0] * (1 if side == "left" else -1), -v[1], -v[2]])   # 미쿠 [바깥, 위, 앞] → MediaPipe 축
        d = P[w] - P[s]
        vh, u, sign = C.elbow_axis(to_mp(d), np.array(a["pole"], float))                  # 바깥 기준 좌표에서 계산(to_mp는 자기 역변환)
        th = np.radians(elbow_deg) * sign
        n = to_mp(u * np.cos(th) + np.cross(vh, u) * np.sin(th))
        P[e] = P[s] + d / 2 + n * np.sqrt((ARM_H / 2) ** 2 - (np.linalg.norm(d) / 2) ** 2)
    g = gestures or {}
    t = np.radians(lean_deg)   # 화면에서 오른쪽(= 사람 왼쪽)으로 몸 전체를 기울임. 엉덩이 중점 중심
    P = P @ np.array([[np.cos(t), np.sin(t), 0], [-np.sin(t), np.cos(t), 0], [0, 0, 1]])
    return {"joints": [{"mp_world": p.tolist(), "visibility": 1.0} for p in P],
            "hands": {"left": {"gesture": g.get("left")}, "right": {"gesture": g.get("right")}, "two_hand_heart": heart},
            "face": {"preset": face, "scores": {"happy": happy}, "head_deg": head_deg}}


def human(result):
    return [c for c in result["candidates"] if c["source"] == "human"]


# 1) 프리셋 기본 위치 복원
for pid in C.LIB["arms"]:
    if pid in C.NOT_OBSERVABLE:
        continue
    for side in ("left", "right"):
        other = "right" if side == "left" else "left"
        for mirror in (False, True):
            u = fake_user({(other if mirror else side): pid})
            c = human(C.generate(u, FLOOR, mirror))[0]
            arm = c["combo"]["arms"][side]
            assert arm["id"] == pid, (pid, side, mirror, arm)
            assert all(abs(v) < 0.002 for v in arm["params"].values()), (pid, side, arm)
            assert c["fidelity"][f"{side}_arm_residual_m"] < 0.002 and c["mirror"] is mirror
            assert c["combo"]["arms"][other]["id"] == "A01"
print("1) 팔 프리셋 12종 × 좌우 × 거울: 기본 위치 복원 통과")

# 팔꿈치 방향 복원 + 그림에서 같은 쪽으로 도는지
import preview as V
for pid in ("A03", "A08", "A11", "A01"):
    for side in ("left", "right"):
        for deg in (-30, 30):
            u = fake_user({side: pid}, elbow_deg=deg)
            arm = human(C.generate(u, FLOOR))[0]["combo"]["arms"][side]
            assert arm["id"] == pid and abs(arm["params"]["elbow"] - deg) <= 1, (pid, side, deg, arm)
            # 사람 팔꿈치와 그림 팔꿈치가 어깨 기준 같은 방향인지 (미쿠 좌표로 비교)
            P = np.array([j["mp_world"] for j in u["joints"]]); s_, e_, _w = C.ARM[side]
            want = (P[e_] - P[s_]) * [1, -1, -1]
            sh, el, _h = V.skeleton({"base": {"id": "B01"}, "arms": {side: arm}})[f"{side}_arm"]
            cos = want @ (el - sh) / (np.linalg.norm(want) * np.linalg.norm(el - sh))
            assert cos > 0.99, (pid, side, deg, cos)
up, down = (V.skeleton({"base": {"id": "B01"}, "arms": {"left": {"id": "A03", "params": {"elbow": d}}}})["left_arm"][1] for d in (40, -40))
assert up[0] + up[1] > down[0] + down[1], "elbow + 는 팔꿈치가 바깥/위로"
print("   팔꿈치 방향 ±30° 복원, 그림 팔꿈치 방향 일치 통과")

# 범위 밖 손 위치: 파라미터가 허용 범위 안에서 잘리고 남은 차이가 fidelity에 기록
u = fake_user({"left": "A03"})
u["joints"][15]["mp_world"][1] -= 0.2 / K                    # 손목을 미쿠 기준 20cm 더 위로
arm = human(C.generate(u, FLOOR))[0]
rng = {c["key"]: (c["min"], c["max"]) for c in C.LIB["arms"][arm["combo"]["arms"]["left"]["id"]]["controls"]}
assert all(rng[k][0] <= v <= rng[k][1] for k, v in arm["combo"]["arms"]["left"]["params"].items())
print("   범위 밖 손 위치 → 파라미터 범위 안:", arm["combo"]["arms"]["left"], arm["fidelity"])

# 가려진 팔 → 기본 팔
u = fake_user({"left": "A03"})
u["joints"][15]["visibility"] = 0.2
c = human(C.generate(u, FLOOR))[0]
assert c["combo"]["arms"]["left"] == {"id": "A01", "params": {}} and c["observed"]["left_arm"] == "default_low_visibility"

# 2) 손동작·표정
c = human(C.generate(fake_user({"left": "A03"}, {"left": "Victory"}, face="happy", happy=0.9), FLOOR))[0]
assert c["combo"]["fingers"]["left"]["id"] == "H05" and c["combo"]["fingers"]["right"]["id"] == "H01"
assert c["combo"]["wrists"] == {"left": {"id": "W01", "params": {"faceCamera": 1}}}
assert c["combo"]["expression"]["id"] == "E11" and c["collection_hint"] == "COL_V"
assert c["preserve"] == [{"side": "left", "part": "fingers", "gesture": "peace"}]
c = human(C.generate(fake_user(gestures={"right": "Open_Palm"}, face="happy", happy=0.4), FLOOR))[0]
assert c["combo"]["fingers"]["right"]["id"] == "H02" and c["combo"]["expression"]["id"] == "E01" and "wrists" not in c["combo"]
c = human(C.generate(fake_user({"left": "A05"}, {"left": "Victory"}), FLOOR))[0]
assert not C.LIB["arms"][c["combo"]["arms"]["left"]["id"]]["contact"], "브이 손에 접촉 프리셋이 나오면 안 됨"
r = C.generate(fake_user({"left": "A08", "right": "A08"}, heart=True, face="surprised"), FLOOR)
c = human(r)[0]
assert c["combo"]["coop"]["id"] == "C01" and "arms" not in c["combo"] and c["combo"]["expression"]["id"] == "E06"
assert [x["combo_ref"] for x in r["candidates"] if x["source"] == "preset"][:2] == ["COL_HEART", "COL_HALF"]
# 몸통 기울임·고개
c = human(C.generate(fake_user({"left": "A03"}, lean_deg=12, head_deg={"yaw": 20, "pitch": -10, "roll": 30}), FLOOR))[0]["combo"]
assert c["torso"] == {"T07": 12} and c["head"] == {"N01": 20, "N02": 18, "N03": -10}, (c.get("torso"), c.get("head"))
assert c["arms"]["left"]["id"] == "A03" and abs(c["arms"]["left"]["params"]["up"]) < 0.002, "몸이 기울어도 팔은 몸 기준으로 같아야 함"
c = human(C.generate(fake_user(lean_deg=12, head_deg={"yaw": 20, "pitch": -10, "roll": 30}), FLOOR, mirror=True))[0]["combo"]
assert c["torso"] == {"T07": -12} and c["head"] == {"N01": -20, "N02": -18, "N03": -10}
c = human(C.generate(fake_user(lean_deg=3, head_deg={"yaw": 60, "pitch": 2, "roll": -50}), FLOOR))[0]["combo"]
assert "torso" not in c and c["head"] == {"N01": 35, "N02": -22}, c.get("head")      # 작은 각도는 생략, 큰 각도는 범위에서 자름
assert "head" not in human(C.generate(fake_user(), FLOOR))[0]["combo"]
# 두 손 모음: 가슴 앞 C04 / 골반 앞 C05 / 머리 위는 세트 없음
def hands_at(y, z=-0.15, half=0.04):
    u = fake_user()
    u["joints"][15]["mp_world"], u["joints"][16]["mp_world"] = [half, y, z], [-half, y, z]
    return human(C.generate(u, FLOOR))[0]
c = hands_at(-0.35)
assert c["combo"]["coop"] == {"id": "C04", "params": {"gap": round(0.08 * K, 3)}} and "arms" not in c["combo"], c["combo"]
assert c["observed"] == {"left_arm": "coop", "right_arm": "coop"} and c["preserve"][0]["gesture"] == "hands_together"
assert hands_at(-0.05)["combo"]["coop"]["id"] == "C05"
assert "coop" not in hands_at(-0.95)["combo"] and "coop" not in hands_at(-0.35, half=0.15)["combo"]
print("2) 브이·손바닥·양손 하트·두 손 모음·표정·몸통 기울임·고개 대응 통과")

# 3) 장면
def scene_from(tmp, info):
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "spatial_info.json").write_text(json.dumps(info), encoding="utf-8")
    return C.load_scene(tmp, [])

tmp = Path("out") / "_test_scene"
v5 = {"schema_version": "geometry.v5", "ground_plane": {"camera_height_m": 1.7},
      "candidates": {"floor": {"id": 1}, "seats": [{"id": 2, "height_m": 0.449, "on_object": "sofa"},
                                                    {"id": 3, "height_m": 0.70, "on_object": "chair"},
                                                    {"id": 4, "height_m": 0.747, "on_object": "table"}]}}
bases = lambda r: [(c["combo"]["base"]["id"], c["requires"].get("seat_ids")) for c in human(r)]
u = fake_user({"left": "A03"})
assert bases(C.generate(u, C.load_scene(None, []))) == [("B01", None)]
assert bases(C.generate(u, scene_from(tmp, {**v5, "candidates": {"floor": {"id": 1}, "seats": []}}))) == [("B01", None)]
assert bases(C.generate(u, scene_from(tmp, v5))) == [("B01", None), ("B05", [2]), ("B07", [3])]   # 테이블 상판(4)은 제외
r = C.generate(fake_user({"left": "A03"}, sit=True), scene_from(tmp, v5))
assert r["candidates"][0]["combo"]["base"]["id"] == "B05", "사람이 앉아 있으면 앉기 후보가 먼저"
r = C.generate(u, scene_from(tmp, {"schema_version": "geometry.v5", "ground_plane": None, "candidates": None}))
assert r["candidates"] == [] and r["failure"]["code"] == "NO_SUPPORT"
real = Path("ref/MICUT--placement-decision-data")
if real.exists():
    assert bases(C.generate(u, C.load_scene(real, [])))[0] == ("B01", None)
print("3) 장면별 기본 자세(기하 없음·바닥만·좌석·지지면 없음) 통과")

# 4) 구조
example = json.loads(Path("examples/pose_candidates.example.json").read_text(encoding="utf-8"))
r = C.generate(fake_user({"left": "A03"}, {"left": "Victory"}), scene_from(tmp, v5), job_id="j_test", person_id="p0")
assert set(r) == set(example), set(r) ^ set(example)
assert len(r["candidates"]) <= C.MAX_CANDIDATES and [c["candidate_id"] for c in r["candidates"]] == [f"c{i}" for i in range(len(r["candidates"]))]
assert [c["score"] for c in r["candidates"]] == sorted((c["score"] for c in r["candidates"]), reverse=True)
for c in r["candidates"]:
    ex = next(e for e in example["candidates"] if e["source"] == c["source"])
    assert set(c) == set(ex), (c["source"], set(c) ^ set(ex))
    assert "camera" not in c["combo"] and "reference" not in c["combo"]
solo = C.generate(None, FLOOR)
assert solo["person"] is None and solo["candidates"] and {c["source"] for c in solo["candidates"]} == {"scene", "preset"}
assert [c["relation"] for c in r["candidates"]].count("same") >= 2 and "pair" in [c["relation"] for c in r["candidates"]], "따라하기 변형만으로 다 차면 안 됨"
sea = C.generate(None, {**FLOOR, "tags": ["sea"]})
assert sea["candidates"][0]["source"] == "song" and sea["candidates"][0]["combo_ref"] == "MV08"  # 심해 소녀. MV12는 공중 자세라 보류
for cid, combo in C.LIB["combos"].items():
    C.check_ids(combo)
print("4) 출력 구조·정렬·단독샷·노래 태그·저장 조합 27개 ID 통과")

# 5) 공개 사진 실제 결과
u = json.loads(Path("examples/unsplash_v/pose_info.json").read_text(encoding="utf-8"))["user"]
c = human(C.generate(u, FLOOR))[0]
assert c["combo"]["arms"]["left"]["id"] == "A03" and c["combo"]["fingers"]["left"]["id"] == "H05", c["combo"]["arms"]
print("5) examples/unsplash_v: 얼굴 옆 브이 →", c["combo"]["arms"]["left"])

# 7) 장면 태그 자동 부여와 장면별 후보 차이 (같은 사람, 장면만 다름)
import scene_tags
v5wall = {**v5, "objects": [{"id": 4, "label": "sofa"}], "surfaces": [{"id": "wall_1", "kind": "wall"}, {"id": "seat_2", "kind": "seat"}]}
scene_from(tmp, v5wall)
assert scene_tags.tags_for(None, tmp) == ["indoor", "seat", "wall"] and scene_tags.tags_for(None, None) == []
scene_from(tmp, {**v5, "candidates": {"floor": {"id": 1}, "seats": [{"id": 4, "height_m": 0.75, "on_object": "table"}]}})
assert scene_tags.tags_for(None, tmp) == [], "테이블 상판만 있으면 seat 아님"
def ids(info, manual=()):
    scene_from(tmp, info)
    r = C.generate(fake_user({"left": "A03"}, {"left": "Victory"}), C.load_scene(tmp, sorted(set(manual) | set(scene_tags.tags_for(None, tmp)))))
    return r, [(c["source"], c["combo"]["base"]["id"], c.get("combo_ref")) for c in r["candidates"]]
bare = {**v5, "candidates": {"floor": {"id": 1}, "seats": []}}
(_, a), (_, b), (rw, w) = ids(bare), ids(v5), ids(v5wall)
assert a != b and b != w and a != w, "장면이 다르면 후보 목록이 달라야 함"
assert ("song", "B01", "MV09") in w and ("song", "B01", "MV09") not in b                 # 벽이 있을 때만 벽 기대기 조합
mv09 = next(c for c in rw["candidates"] if c.get("combo_ref") == "MV09")
assert mv09["requires"]["wall"] is True and mv09["requires"]["surface_ids"] == ["wall_1"] and mv09["combo"]["wall"] is True
assert ("human", "B05", None) in b and ("human", "B05", None) not in a
if real.exists():
    assert scene_tags.tags_for(None, real) == ["indoor", "seat"]
print("7) 장면 태그(seat·wall·indoor)와 장면별 후보 차이 통과")

# 8) 단독샷 부품 조합(from_scene): 태그에 따라 달라지고, 같은 입력이면 같은 결과, 값은 프리셋 범위 안
def control_ok(group, pid, key, v):
    ctl = C.LIB[group][pid].get("controls") or [C.LIB[group][pid].get("control")]
    c = next((c for c in ctl if c and c["key"] in (key, "value")), None)
    return c is None or c["min"] <= v <= c["max"]

def composed(tags, seats=()):
    r = C.generate(None, {**FLOOR, "tags": tags, "seats": [{"id": i, "height_m": 0.45} for i in seats]})
    return [c for c in r["candidates"] if c["source"] == "scene"], r

plain, r0 = composed([])
assert len(plain) == C.COMPOSE["count"] and composed([])[1] == r0, "같은 입력이면 같은 결과"
assert len({c["combo"]["meta"]["id"] for c in plain}) == len(plain), "손짓이 겹치면 안 됨"
assert any(c["source"] == "preset" for c in r0["candidates"]), "저장 조합도 1개는 남음(종류별 1개 우선)"
looks = {}
for tags in ([], ["sea", "sky", "outdoor"], ["indoor", "night"], ["stage"]):
    cs, _ = composed(tags)
    looks[tuple(tags)] = [(c["combo"]["meta"]["id"], c["combo"]["expression"]["id"]) for c in cs]
    for c in cs:
        k = c["combo"]
        C.check_ids(k)
        assert c["combo_ref"] is None and c["collection_hint"] is None and c["relation"] is None
        for side, a in k.get("arms", {}).items():
            assert all(control_ok("arms", a["id"], key, v) for key, v in a["params"].items())
        assert all(control_ok("head", n, "value", v) for n, v in k["head"].items())
        assert all(control_ok("bases", k["base"]["id"], key, v) for key, v in k["base"]["params"].items())
assert len(set(map(tuple, looks.values()))) == len(looks), f"태그가 다르면 후보가 달라야 함 {looks}"
assert looks[("sea", "sky", "outdoor")][0][0] == "compose:open_arms" and looks[("stage",)][0][0] == "compose:point_camera"
seated, _ = composed(["seat", "indoor"], seats=[2])
assert seated[0]["combo"]["base"]["id"] == "B05" and seated[0]["requires"]["seat_ids"] == [2]
assert seated[0]["combo"]["meta"]["id"] not in [c["combo"]["meta"]["id"] for c in seated[1:]], "앉기로 쓴 손짓을 서기에서 다시 쓰지 않음"
assert not [c for c in C.generate(fake_user({"left": "A03"}), FLOOR)["candidates"] if c["source"] == "scene"], "사람이 있으면 부품 조합 안 함"
print("8) 단독샷 부품 조합: 태그별 차이·같은 입력 같은 결과·범위·좌석 통과", looks[("sea", "sky", "outdoor")][:2])

# 6) 확인 그림(preview.py): 손 위치 = 기준점 + offset, 팔 마디 길이 유지, 그림 생성
B = C.BODY
for pid, a in C.LIB["arms"].items():
    J = V.skeleton({"base": {"id": "B01"}, "arms": {"left": {"id": pid, "params": {}}, "right": {"id": pid, "params": {}}}})
    for side, sg in (("left", 1), ("right", -1)):
        sh, el, hand = J[f"{side}_arm"]
        origin = {"shoulder": sh, "head": [0, B["head_anchor_y"], 0], "chest": [0, B["chest_anchor_y"], 0], "hips": [0, B["hips_anchor_y"], 0]}[a["anchor"]]
        want = np.array(origin) + np.array(a["offset"]) * [sg, 1, 1]
        assert np.allclose(hand, want, atol=1e-6), (pid, side, hand, want)          # 기본 위치는 전부 팔 길이 안
        assert abs(np.linalg.norm(el - sh) - B["upper_arm"]) < 1e-6 and abs(np.linalg.norm(hand - el) - (B["arm_length"] - B["upper_arm"])) < 1e-6
assert np.allclose(V.skeleton({"base": {"id": "B01"}})["left_arm"][2][0], -V.skeleton({"base": {"id": "B01"}})["right_arm"][2][0])  # 좌우 대칭
far = V.skeleton({"base": {"id": "B01"}, "arms": {"left": {"id": "A09", "params": {"reach": 0.3, "up": 0.08}}}})["left_arm"]
assert np.linalg.norm(far[2] - far[0]) <= B["arm_length"], "팔 길이를 넘는 목표는 당겨져야 함"
sit, stand = V.skeleton({"base": {"id": "B05"}}), V.skeleton({"base": {"id": "B01"}})
assert sit["seat"] is not None and sit["neck"][1] < stand["neck"][1] and sit["left_leg"][1][2] > 0   # 앉으면 몸이 내려가고 무릎이 앞으로
assert V.arm_specs(C.LIB["combos"]["COL_HEART"]) == {"left": ("A08", {}), "right": ("A08", {})}
assert V.arm_specs(C.LIB["combos"]["COL_CHEEK"])["right"][0] == "A05" and V.arm_specs(C.LIB["combos"]["MV05"])["left"][0] == "A12"
for c in C.generate(fake_user({"left": "A03"}, {"left": "Victory"}), scene_from(tmp, v5))["candidates"]:
    assert V.panel(c["combo"], V.describe(c)).size == (V.W, V.H)
print("6) 확인 그림: 팔 프리셋 13종 손 위치·마디 길이, 팔 길이 초과 당김, 앉기, 협동 세트 팔 통과")
print("전부 통과")
