"""사람 포즈 추출: 전신 사진 1장 → 관절 33개 JSON (좌표 규칙은 micut-depth spatial_info.json과 동일).

사용:
  .venv\\Scripts\\python pose.py photos\\사진.jpg            # 2D 픽셀 + MediaPipe 상대 3D
  .venv\\Scripts\\python pose.py --geo <기하 결과 폴더>       # + 바닥 기준 월드 좌표 (폴더의 image.jpg 사용)
  .venv\\Scripts\\python pose.py photos\\사진.jpg --geo <폴더>   # 같은 사진의 원본 + 기하 결과 (손·얼굴 인식은 원본 해상도가 유리)
산출물: out/<이름>/ 아래
  people.json(인물 목록), people/pN.json(인물별 상세), people_mask.png(픽셀값 = 인물 번호 + 1), pose_check.jpg
  pose_info.json, person_mask.png = 추천 인물 1명 (여러 명 지원 전 형식 그대로)
"""
import argparse, json
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

WORK_LONG_SIDE = 1024  # micut-depth와 같은 해상도 → 픽셀 좌표가 depth.npy와 1:1
MODEL = Path(__file__).parent / "models" / "pose_landmarker_heavy.task"
DEFAULT_F35 = 24.0  # EXIF 없을 때 가정 (아이폰 메인 렌즈)
FEET_MIN_VIS = 0.5  # 발 관절 visibility가 이보다 낮으면 feet_ok = false (재촬영 안내 대상). 손목·코에도 같은 기준
GESTURE_MODEL = MODEL.with_name("gesture_recognizer.task")
FACE_MODEL = MODEL.with_name("face_landmarker.task")
CROP_OUT = 256  # 손·얼굴을 잘라 이 크기로 확대해서 인식. 전신 사진 원본 그대로는 손 0개·얼굴 0개 탐지 (예제 사진 실측)
HANDS = {"left": (15, 19, 17, 11, 13), "right": (16, 20, 18, 12, 14)}  # 손목, 검지, 새끼, 같은 쪽 어깨, 팔꿈치
V_MIN_GAP = 1.2  # Victory: 검지·중지 끝 간격이 뿌리 간격의 이 배수 이상 (임시값, 붙인 사례 1장 기준)
SAME_PERSON_IOU = 0.7  # 두 사람의 화면 범위가 이만큼 겹치면 같은 사람이 두 번 잡힌 것으로 봄. 중복은 0.89·0.92, 서로 다른 두 사람은 0.18 이하였음(공개 사진 4장)
MAX_PEOPLE = 5  # 한 사진에서 찾을 최대 인원
COVER_PAD = 0.25  # 찾은 사람을 가릴 때 보이는 관절의 가로 범위에 더하는 여유(어깨너비의 배수). 마스크 전체로 가리면 붙어 선 옆 사람까지 지워졌음(공개 사진 1장). 이 값 하나만 시험함
CROP_PAD = 0.1  # 가린 사진에서 찾은 사람을 원본에서 다시 확인할 때 자르는 여유(범위 크기의 배수). 0.1·0.3 모두 진짜 3명 통과, 바위 1건 탈락
MIN_HEIGHT_RATIO = 0.15  # 사람 높이 ÷ 사진 높이가 이보다 작으면 따라하기 대상 아님(too_small). 임시값: 0.2 근처인 V1·doubleV1·V3도 손은 찾음
ARM_JOINTS = [11, 12, 13, 14, 15, 16]  # 어깨·팔꿈치·손목. 절반 넘게 안 보이면 따라하기 대상 아님(low_visibility)
EXPR_MIN = 0.3  # 표정 점수 최고값이 이보다 낮으면 neutral (임시값, 실제 사진으로 조정 필요)

NAMES = ["nose", "left_eye_inner", "left_eye", "left_eye_outer", "right_eye_inner", "right_eye",
         "right_eye_outer", "left_ear", "right_ear", "mouth_left", "mouth_right",
         "left_shoulder", "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist",
         "left_pinky", "right_pinky", "left_index", "right_index", "left_thumb", "right_thumb",
         "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle",
         "left_heel", "right_heel", "left_foot_index", "right_foot_index"]
L_SH, R_SH, L_HIP, R_HIP = 11, 12, 23, 24
FEET = [27, 28, 29, 30, 31, 32]       # 발목·뒤꿈치·발끝 (신뢰도 판정)
SOLES = [29, 30, 31, 32]              # 뒤꿈치·발끝 (바닥 접점)
BONES = [(11, 12), (11, 13), (13, 15), (12, 14), (14, 16), (11, 23), (12, 24), (23, 24),
         (23, 25), (25, 27), (27, 29), (29, 31), (27, 31), (24, 26), (26, 28), (28, 30), (30, 32), (28, 32)]


# ---------- 카메라 / 기하 (micut-depth/pipeline.py와 같은 규칙) ----------

def intrinsics(exif, w, h):
    """micut-depth intrinsics_from_exif와 같은 식. EXIF가 없으면 24mm 가정 + assumed 표시."""
    f35 = exif.get_ifd(0x8769).get(0xA405)  # FocalLengthIn35mmFilm
    fx = float(f35 or DEFAULT_F35) / 36.0 * max(w, h)
    return {"fx": fx, "fy": fx, "cx": w / 2.0, "cy": h / 2.0,
            "focal_35mm": float(f35 or DEFAULT_F35), "assumed": not f35}


def ray_hit_floor(uv, K, n, d):
    """픽셀 (N,2) → 카메라 광선과 바닥 평면 n·p + d = 0의 교점 (N,3, 카메라 좌표)."""
    ray = np.c_[(uv[:, 0] - K["cx"]) / K["fx"], (uv[:, 1] - K["cy"]) / K["fy"], np.ones(len(uv))]
    return ray * (-d / (ray @ n))[:, None]


def to_world(joints_mp, uv, K, plane, depth):
    """MediaPipe 상대 3D를 바닥 기준 월드 좌표로. 위치는 발 광선∩바닥, 모양·방향은 MediaPipe."""
    n, d = np.array(plane["normal_cam"]), plane["d"]
    R, t = np.array(plane["cam_to_world"]["R"]), np.array(plane["cam_to_world"]["t"])
    # 바닥 접점: 발 관절 깊이값은 몸 표면·가림 때문에 부정확 → 픽셀 광선과 바닥 평면의 교점 사용
    soles_w = ray_hit_floor(uv[SOLES], K, n, d) @ R.T + t
    anchor = soles_w.mean(0)
    anchor[1] = 0.0
    # MediaPipe world는 x 오른쪽, y 아래, z 멀어짐 = 카메라 좌표와 같은 축 → R만 곱하면 월드 축
    rel = joints_mp @ R.T
    shift = anchor - rel[SOLES].mean(0)
    shift[1] = -rel[SOLES][:, 1].min()  # 가장 낮은 발바닥 관절을 Y=0에
    jw = rel + shift
    # 정면 방향: 사람 왼쪽(왼-오른 어깨·엉덩이) 수평 성분 → 위쪽과 외적. 카메라를 보면 [0,0,-1]
    left = (jw[L_SH] - jw[R_SH]) + (jw[L_HIP] - jw[R_HIP])
    left[1] = 0.0
    facing = np.cross([0.0, 1.0, 0.0], left)
    facing /= np.linalg.norm(facing) + 1e-12
    # 검증 지표: 엉덩이 중심 픽셀의 depth.npy 값 vs 계산된 엉덩이 z (같은 사진의 기하 결과일 때만 의미)
    hip_cam = R.T @ ((jw[L_HIP] + jw[R_HIP]) / 2 - t)
    hu, hv = ((uv[L_HIP] + uv[R_HIP]) / 2).astype(int)
    hip_depth = float(np.median(depth[max(hv - 2, 0):hv + 3, max(hu - 2, 0):hu + 3]))
    return {
        "anchor_type": "feet_center_on_ground",
        "anchor_position": anchor.round(4).tolist(),
        "facing_direction": facing.round(4).tolist(),
        "soles_on_floor": {NAMES[i]: p.round(4).tolist() for i, p in zip(SOLES, soles_w)},
        "joints_world": [p.round(4).tolist() for p in jw],
        "check": {"hip_depth_npy_m": round(hip_depth, 3), "hip_z_computed_m": round(float(hip_cam[2]), 3),
                  "hip_depth_diff_m": round(float(hip_cam[2]) - hip_depth, 3)},
        "note": "world_frame은 spatial_info와 동일(바닥 Y=0, Y 위, Z 앞, m). 위치=발 광선∩바닥, "
                "모양=MediaPipe 추정 3D(키는 사람 평균 기준 추정이라 실제와 다를 수 있음)",
    }


# ---------- 포즈 ----------

_MODELS = {}


@contextmanager
def model(key, create):
    """인식 모델을 처음 쓸 때 한 번만 읽고 재사용(여러 명·여러 장·서버 상주용, 읽는 데 약 1초). 프로세스가 끝날 때까지 안 닫음."""
    if key not in _MODELS:
        _MODELS[key] = create()
    yield _MODELS[key]


def detect(img):
    import mediapipe as mp
    v = mp.tasks.vision
    opts = v.PoseLandmarkerOptions(base_options=mp.tasks.BaseOptions(model_asset_path=str(MODEL)),
                                   running_mode=v.RunningMode.IMAGE, num_poses=MAX_PEOPLE,
                                   output_segmentation_masks=True)
    with model("pose", lambda: v.PoseLandmarker.create_from_options(opts)) as lm:
        r = lm.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.asarray(img)))
        # 마스크는 landmarker 메모리를 가리킴 → 닫히기 전에 복사 (안 하면 segfault)
        return [(l, wl, m.numpy_view().squeeze().copy())
                for l, wl, m in zip(r.pose_landmarks, r.pose_world_landmarks, r.segmentation_masks or [])]


def observe(dets, size, part=None):
    """detect() 결과 → 사람별 dict(uv 픽셀, vis, presence, mp_world, mask, box = 화면에서 차지하는 범위).
    part = 사진의 일부를 잘라 찾았을 때 그 조각의 위치 [x0, y0, x1, y1] → 관절·마스크를 사진 전체 좌표로 옮김."""
    w, h = size
    x0, y0, x1, y1 = part or (0, 0, w, h)
    out = []
    for lms, wlms, mask in dets:
        uv = np.array([[x0 + p.x * (x1 - x0), y0 + p.y * (y1 - y0)] for p in lms])  # 정규화 좌표 → 픽셀 (micut-depth와 같은 연속 좌표)
        if part:
            whole = np.zeros((h, w), np.float32)
            whole[y0:y1, x0:x1] = np.asarray(Image.fromarray(mask).resize((x1 - x0, y1 - y0)))
            mask = whole
        rows = np.where((mask > 0.5).any(1))[0]
        cols = np.where((mask > 0.5).any(0))[0]
        # 범위: 마스크(없으면 화면 안 관절)
        box = ([cols[0], rows[0], cols[-1] + 1, rows[-1] + 1] if len(rows) else
               np.r_[uv.min(0).clip(0, [w, h]), uv.max(0).clip(0, [w, h])].tolist())
        out.append({"uv": uv, "vis": np.array([p.visibility for p in lms]), "presence": [p.presence for p in lms],
                    "mp_world": np.array([[p.x, p.y, p.z] for p in wlms]), "mask": mask, "rows": rows,
                    "box": [float(b) for b in box]})
    return out


def overlap(a, b):
    """두 범위의 겹침(IoU)."""
    iw, ih = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    inter = max(iw, 0) * max(ih, 0)
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def unique(kept, found):
    """found 중 kept(와 서로)와 겹치지 않는 사람만. 같은 사람이 두 번 잡히는 경우가 있음(손 흔드는 사진: 범위가 87% 겹치는
    두 결과) → 겹치면 관절이 더 잘 보이는 쪽만."""
    add = []
    for p in sorted(found, key=lambda p: -p["vis"].mean()):
        if all(overlap(p["box"], q["box"]) < SAME_PERSON_IOU for q in kept + add):
            add.append(p)
    return add


def cover(img, people):
    """찾은 사람을 회색으로 가린 사진. 마스크 중 그 사람의 보이는 관절 가로 범위(+여유) 안쪽만 가림."""
    a = np.asarray(img).copy()
    for p in people:
        seen = p["uv"][p["vis"] > FEET_MIN_VIS]
        if not len(seen):
            continue
        pad = COVER_PAD * np.linalg.norm(p["uv"][11] - p["uv"][12])
        m = p["mask"] > 0.3
        m[:, :max(int(seen[:, 0].min() - pad), 0)] = False
        m[:, max(int(seen[:, 0].max() + pad), 0):] = False
        a[m] = 127
    return Image.fromarray(a)


def find_people(img, full, s):
    """사진 속 사람 전부(중복 제거). img = 작업 크기 사진, full = 원본 해상도, s = img/full 배율.
    MediaPipe는 나란히 서거나 붙어 선 사람을 한 번에 다 못 잡음(공개 여러 명 사진 5장 중 3장) → 찾은 사람을 가리고 다시 찾기를
    새 사람이 안 나올 때까지 반복. 가린 사진에서는 바위가 사람으로 잡힌 적이 있어, 가리지 않은 원본에서 그 자리만 잘라
    다시 찾았을 때도 나오는 사람만 받고 관절·마스크도 그 결과를 씀."""
    w, h = img.size
    people = unique([], observe(detect(img), img.size))
    while people and len(people) < MAX_PEOPLE:
        new = []
        for c in unique(people, observe(detect(cover(img, people)), img.size)):
            x0, y0, x1, y1 = c["box"]
            px, py = (x1 - x0) * CROP_PAD, (y1 - y0) * CROP_PAD
            part = [int(max(x0 - px, 0)), int(max(y0 - py, 0)), int(min(x1 + px, w)), int(min(y1 + py, h))]
            again = observe(detect(full.crop([round(v / s) for v in part])), img.size, part)
            again.sort(key=lambda p: -overlap(p["box"], c["box"]))
            new += unique(people + new, again[:1])
        if not new:
            break
        people += new
    return people[:MAX_PEOPLE]


TIP, PIP, MCP = [8, 12, 16, 20], [6, 10, 14, 18], [5, 9, 13, 17]  # 손 랜드마크: 검지·중지·약지·새끼


def finger_states(world_lm):
    """손 world 랜드마크 21개 → 손가락별 펴짐. MediaPipe 기본 분류기는 자른 위치·좌우반전에 따라 같은 V가
    Victory/None으로 뒤집혀서(실측) 랜드마크 규칙을 씀."""
    q = np.array([[c.x, c.y, c.z] for c in world_lm])
    def straight(a, b, c):  # a→b, b→c가 거의 일직선 (37도 이내)
        u, w = q[b] - q[a], q[c] - q[b]
        return bool(u @ w / (np.linalg.norm(u) * np.linalg.norm(w) + 1e-9) > 0.8)
    st = {n: straight(m, pp, tp) and bool(np.linalg.norm(q[tp] - q[0]) > np.linalg.norm(q[pp] - q[0]))
          for n, m, pp, tp in zip(["index", "middle", "ring", "pinky"], MCP, PIP, TIP)}
    st["thumb"] = straight(2, 3, 4) and bool(np.linalg.norm(q[4] - q[5]) > np.linalg.norm(q[3] - q[5]))    # 검지·중지 끝 간격 / 뿌리 간격: 붙인 두 손가락 0.93, 벌린 V 1.41~2.54 (실측). 두 손가락 방향 각도는 구분 못 함
    st["tip_gap_ratio"] = round(float(np.linalg.norm(q[8] - q[12]) / np.linalg.norm(q[5] - q[9])), 2)
    return st


def hand_rule(f):
    """펴진 손가락 조합 → 제스처 (MediaPipe 이름과 맞춤). 해당 없으면 None."""
    four = (f["index"], f["middle"], f["ring"], f["pinky"])
    if four == (True, True, False, False) and f["tip_gap_ratio"] >= V_MIN_GAP:  # 붙인 두 손가락은 V 아님
        return "Victory"
    if all(four) and f["thumb"]:
        return "Open_Palm"
    if not any(four) and not f["thumb"]:
        return "Closed_Fist"
    return None


def two_hand_heart(lp, rp):
    """양손 하트: 두 손의 엄지 끝끼리, 검지 끝끼리가 붙어 있음 (픽셀, 손바닥 크기 기준)."""
    if lp is None or rp is None:
        return False
    palm = (np.linalg.norm(lp[0] - lp[9]) + np.linalg.norm(rp[0] - rp[9])) / 2  # 손목~중지 뿌리
    return bool(np.linalg.norm(lp[4] - rp[4]) < 0.6 * palm and np.linalg.norm(lp[8] - rp[8]) < 0.6 * palm)


def crop(full, center, size, s):
    """작업 해상도(1024) 좌표로 정한 영역을 원본 해상도 사진에서 잘라 확대. box는 작업 해상도 좌표로 반환."""
    h = size / 2
    box = [center[0] - h, center[1] - h, center[0] + h, center[1] + h]
    a = full.crop([round(b / s) for b in box]).resize((CROP_OUT, CROP_OUT), Image.LANCZOS)
    return np.asarray(a), [round(b) for b in box]


def hands_and_face(full, s, uv, vis):
    """관절 위치로 손·얼굴을 잘라 확대 → 제스처(MediaPipe 기본 7종)·표정(blendshape 규칙).
    full = 원본 해상도 사진, s = 작업 해상도 / 원본. 1024로 줄인 사진에서 자르면 전신 사진의 손(10~20px)이 뭉개져 탐지 실패."""
    import mediapipe as mp
    v, base = mp.tasks.vision, mp.tasks.BaseOptions
    to_mp = lambda a: mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(a))

    hands = {}
    opts = v.GestureRecognizerOptions(base_options=base(model_asset_path=str(GESTURE_MODEL)), num_hands=2)
    with model("hand", lambda: v.GestureRecognizer.create_from_options(opts)) as rec:
        for side, (w, i, p, sh, el) in HANDS.items():
            hand = {"detected": False, "gesture": None, "mp_gesture": None, "fingers": None,
                    "raised": bool(uv[w, 1] < uv[sh, 1]),  # 손목이 같은 쪽 어깨보다 위 = 손들기
                    "crop_px": None, "_px": None}
            if vis[w] >= FEET_MIN_VIS:
                # 포즈의 index 점은 손가락 뿌리 → 손가락 방향으로 중심을 옮겨야 V처럼 든 손가락이 안 잘림
                L = np.linalg.norm(uv[i] - uv[w])
                for grow in (1, 2):  # 손가락이 영역 가장자리에 닿으면 잘린 것 → 2배로 다시 (카메라 쪽으로 뻗은 손은 짧아 보임)
                    a, box = crop(full, uv[w] + 1.2 * (uv[i] - uv[w]), max(6 * L, 64) * grow, s)
                    r = rec.recognize(to_mp(a))
                    edge = any(min(q.x, q.y) < 0.02 or max(q.x, q.y) > 0.98 for lm in r.hand_landmarks for q in lm)
                    if not edge:
                        break
                hand["crop_px"] = box
                if r.hand_landmarks:
                    to_px = lambda lm: np.array([[box[0] + q.x * (box[2] - box[0]), box[1] + q.y * (box[3] - box[1])] for q in lm])
                    # 잘린 영역에 손이 둘이면 포즈의 손목과 가까운 손
                    k = min(range(len(r.hand_landmarks)), key=lambda k: np.linalg.norm(to_px(r.hand_landmarks[k])[0] - uv[w]))
                    fingers = finger_states(r.hand_world_landmarks[k])
                    g = r.gestures[k][0]
                    gesture = hand_rule(fingers)
                    if gesture == "Open_Palm" and uv[w, 1] > uv[el, 1]:  # 내려뜨린 손도 손가락은 펴져 있음 (V1 실측) → 손목이 팔꿈치 위일 때만
                        gesture = None
                    hand.update(detected=True, fingers=fingers, gesture=gesture,
                                mp_gesture=None if g.category_name == "None" else g.category_name,
                                _px=to_px(r.hand_landmarks[k]))
            hands[side] = hand
    lp, rp = hands["left"]["_px"], hands["right"]["_px"]
    if lp is not None and rp is not None:
        palm = (np.linalg.norm(lp[0] - lp[9]) + np.linalg.norm(rp[0] - rp[9])) / 2  # 손목~중지 뿌리
        if np.linalg.norm(lp[0] - rp[0]) < 0.3 * palm:  # 같은 손을 양쪽에서 고름 (V4: 키운 영역에 반대손 V가 들어옴)
            lose = "left" if np.linalg.norm(lp[0] - uv[15]) > np.linalg.norm(rp[0] - uv[16]) else "right"
            hands[lose].update(detected=False, gesture=None, mp_gesture=None, fingers=None, _px=None)
    hands["two_hand_heart"] = two_hand_heart(hands["left"]["_px"], hands["right"]["_px"])
    for side in ("left", "right"):
        hands[side].pop("_px")

    face = {"detected": False, "preset": None, "scores": None, "head_deg": None, "blendshapes": None, "crop_px": None}
    opts = v.FaceLandmarkerOptions(base_options=base(model_asset_path=str(FACE_MODEL)), output_face_blendshapes=True,
                                   output_facial_transformation_matrixes=True)
    if vis[0] >= FEET_MIN_VIS:
        size = max(3 * np.linalg.norm(uv[7] - uv[8]), 3 * np.linalg.norm(uv[0] - (uv[L_SH] + uv[R_SH]) / 2), 64)
        a, face["crop_px"] = crop(full, uv[0], size, s)
        with model("face", lambda: v.FaceLandmarker.create_from_options(opts)) as fl:
            r = fl.detect(to_mp(a))
        if r.face_blendshapes:
            b = {c.category_name: c.score for c in r.face_blendshapes[0]}
            avg = lambda *ks: sum(b[k] for k in ks) / len(ks)
            # 프리셋 이름은 VRM 1.0 표준 표정. 규칙은 임시 (신채민님 표정 목록과 맞춰야 함)
            scores = {"happy": avg("mouthSmileLeft", "mouthSmileRight"),
                      "surprised": avg("jawOpen", "browInnerUp", "eyeWideLeft", "eyeWideRight"),
                      # 웃을 때도 browDown이 올라감 (활짝 웃는 사진 0.78 실측) → 웃음만큼 깎음
                      "angry": avg("browDownLeft", "browDownRight") * (1 - avg("mouthSmileLeft", "mouthSmileRight")),
                      "sad": avg("mouthFrownLeft", "mouthFrownRight")}
            best = max(scores, key=scores.get)
            # 고개 방향(카메라 기준, 도). 얼굴 변환 행렬의 축: x 화면 오른쪽, y 위, z 카메라 쪽
            R = np.array(r.facial_transformation_matrixes[0])[:3, :3]
            fwd, top = R @ [0, 0, 1.0], R @ [0, 1.0, 0]
            face["head_deg"] = {"yaw": round(float(np.degrees(np.arctan2(fwd[0], fwd[2]))), 1),      # + = 화면 오른쪽으로 돌림
                                "pitch": round(float(np.degrees(np.arcsin(np.clip(fwd[1], -1, 1)))), 1),  # + = 위로 듦
                                "roll": round(float(np.degrees(np.arctan2(top[0], top[1]))), 1)}       # + = 정수리가 화면 오른쪽으로 기움
            face.update(detected=True, preset=best if scores[best] >= EXPR_MIN else "neutral",
                        scores={k: round(s, 3) for k, s in scores.items()},
                        blendshapes={k: round(s, 3) for k, s in b.items() if k != "_neutral"})
    return hands, face


def process(image=None, geo=None, job_id=None, out_dir=None):
    """사진 1장 인식 → 결과 파일 저장. 반환 (people.json 내용, 결과 폴더). 사람이 없어도 예외 없이 status로 알림."""
    plane = depth = None
    if geo:
        geo = Path(geo)
        info = json.loads((geo / "spatial_info.json").read_text(encoding="utf-8"))
    if geo and not image:
        img = full = Image.open(geo / "image.jpg").convert("RGB")  # 이미 세우고 1024로 줄인 사진 (원본 없음)
        s = 1.0
        K, image_info = dict(info["camera"]), info["image"]
        plane, depth = info.get("ground_plane"), np.load(geo / "depth.npy")
        name = geo.name
    else:
        src = Image.open(image)
        exif = src.getexif()
        full = ImageOps.exif_transpose(src).convert("RGB")  # 회전 먼저 (micut-depth 주의.md 1번)
        K_full = intrinsics(exif, *full.size)
        s = WORK_LONG_SIDE / max(full.size)
        img = full.resize((round(full.width * s), round(full.height * s)), Image.LANCZOS)
        K = {k: (v * s if k in ("fx", "fy", "cx", "cy") else v) for k, v in K_full.items()}
        image_info = {"file": Path(image).name, "width": img.width, "height": img.height,
                      "original_size": [round(img.width / s), round(img.height / s)], "scale": round(s, 6)}
        name = Path(image).stem
        if geo:  # 원본 사진 + 기하 결과: 손·얼굴은 원본 해상도에서 자르고, 카메라·바닥·깊이는 기하 결과를 씀
            if [img.width, img.height] != [info["image"]["width"], info["image"]["height"]]:
                raise ValueError(f"사진({img.width}x{img.height})과 기하 결과({info['image']['width']}x{info['image']['height']})의 크기가 다름")
            K, plane, depth = dict(info["camera"]), info.get("ground_plane"), np.load(geo / "depth.npy")
    w, h = img.size
    out_dir = Path(out_dir) if out_dir else Path("out") / name
    out_dir.mkdir(parents=True, exist_ok=True)

    result = {"image": image_info,
              "camera": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in K.items()}}
    dump = lambda name, obj: (out_dir / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    ow, oh = image_info.get("original_size", [w, h])
    listing = {"schema_version": "micut.people/0.1", "job_id": job_id, "image": {"width": ow, "height": oh},
               "status": "ok", "people": [], "recommended_person_id": None,
               "policy": {"min_height_ratio": MIN_HEIGHT_RATIO, "min_joint_visibility": FEET_MIN_VIS}}
    try:
        people = find_people(img, full, s)
    except Exception:
        dump("people.json", {**listing, "status": "detection_failed"})
        raise
    if not people:
        result.update(user=None, error="no_person")
        dump("pose_info.json", result)
        listing["status"] = "no_person"
        dump("people.json", listing)
        print(f"저장: {out_dir}  사람 탐지 안 됨 (people.json status no_person, pose_info.json error)")
        return listing, out_dir

    for p in people:
        uv, vis, mp_world, rows = p["uv"], p["vis"], p["mp_world"], p["rows"]
        sole_y = uv[SOLES, 1].max()

        user = {
            "joints": [{"id": i, "name": NAMES[i], "px": uv[i].round(1).tolist(),
                        "visibility": round(float(vis[i]), 3), "presence": round(float(p["presence"][i]), 3),
                        "mp_world": mp_world[i].round(4).tolist()} for i in range(33)],
            "joints_note": {"px": f"{w}x{h} 이미지 픽셀 (u 오른쪽, v 아래)",
                            "mp_world": "MediaPipe pose_world_landmarks 원본: m, 원점 = 양 엉덩이 중앙, "
                                        "x 오른쪽, y 아래, z 카메라에서 멀어짐 (Kalidokit 입력 그대로)",
                            "left/right": "사람 본인 기준 (정면 사진에서 left_*는 화면 오른쪽)"},
            "feet": {"left_heel_px": uv[29].round(1).tolist(), "right_heel_px": uv[30].round(1).tolist(),
                     "left_toe_px": uv[31].round(1).tolist(), "right_toe_px": uv[32].round(1).tolist(),
                     "min_visibility": round(float(vis[FEET].min()), 3),
                     "feet_ok": bool(vis[FEET].min() >= FEET_MIN_VIS)},
            # 발이 잘린 사진은 발 관절이 화면 밖 추정값 → 키 계산 안 함
            "body_height_px": round(float(sole_y - rows[0]), 1) if len(rows) and vis[FEET].min() >= FEET_MIN_VIS else None,
            "body_height_note": "인물 마스크 맨 윗줄 ~ 가장 낮은 뒤꿈치/발끝 관절 (정수리 관절 없음)",
            "mask_png": "person_mask.png (255 = 사람)",
            "world": to_world(mp_world, uv, K, plane, depth) if plane else None,
        }
        user["hands"], user["face"] = hands_and_face(full, s, uv, vis)
        user["hands_face_note"] = ("hands: 사람 본인 기준 좌/우. gesture = 손가락 랜드마크 규칙(Victory, Open_Palm, Closed_Fist) "
                                   "또는 null, mp_gesture = MediaPipe 기본 분류기 결과(참고용, 불안정), fingers = 손가락별 펴짐, "
                                   "raised = 손목이 어깨보다 위, two_hand_heart = 양손 하트. "
                                   "face.preset은 VRM 1.0 표정 이름(happy/surprised/angry/sad/neutral). 규칙·임계값은 임시")
        p["user"] = user
    people = sorted(people, key=lambda p: p["box"][1] - p["box"][3])  # 화면에서 큰 사람부터 p0, p1, ...

    (out_dir / "people").mkdir(exist_ok=True)
    for old in (out_dir / "people").glob("p*.json"):
        old.unlink()
    for i, p in enumerate(people):
        x0, y0, x1, y1 = p["box"]
        ratio = (y1 - y0) / h
        reason = ("too_small" if ratio < MIN_HEIGHT_RATIO else
                  "low_visibility" if (p["vis"][ARM_JOINTS] >= FEET_MIN_VIS).sum() * 2 < len(ARM_JOINTS) else None)
        hd = p["user"]["hands"]
        p["entry"] = {"person_id": f"p{i}",
                      "bbox_norm": [round(x0 / w, 4), round(y0 / h, 4), round(x1 / w, 4), round(y1 / h, 4)],
                      "height_ratio": round(ratio, 3), "confidence": round(float(p["vis"].mean()), 3),
                      "eligible": reason is None, "reason": reason,
                      "gesture_preview": {"left": hd["left"]["gesture"], "right": hd["right"]["gesture"],
                                          "two_hand_heart": hd["two_hand_heart"]}
                                         if hd["left"]["detected"] or hd["right"]["detected"] else None,
                      "pose_ref": f"people/p{i}.json"}
        dump(p["entry"]["pose_ref"], {"person_id": f"p{i}", "mask_value": i + 1, **p["user"]})
    ok = [p for p in people if p["entry"]["eligible"]]
    # 추천 = 따라하기 가능한 사람 중 가장 큰 사람, 같으면 사진 가로 중앙에 가까운 쪽
    main_p = min(ok, key=lambda p: (-p["entry"]["height_ratio"], abs((p["box"][0] + p["box"][2]) / 2 / w - 0.5))) if ok else people[0]
    listing.update(people=[p["entry"] for p in people], recommended_person_id=main_p["entry"]["person_id"] if ok else None)
    dump("people.json", listing)

    # 여러 명 지원 전 형식: 추천 인물(없으면 가장 큰 사람) 1명
    user, mask = main_p["user"], main_p["mask"]
    result.update(person_id=main_p["entry"]["person_id"], user=user)
    dump("pose_info.json", result)
    Image.fromarray(((mask > 0.5) * 255).astype(np.uint8)).save(out_dir / "person_mask.png")
    stack = np.stack([p["mask"] for p in people])           # 겹치는 픽셀은 마스크 값이 큰 사람
    Image.fromarray(((stack.argmax(0) + 1) * (stack.max(0) > 0.5)).astype(np.uint8)).save(out_dir / "people_mask.png")

    over = np.asarray(img).astype(np.float32)
    for p in people:
        tint = np.array([255, 60, 160]) if p is main_p else np.array([90, 140, 255])  # 분홍 = 추천 인물, 파랑 = 나머지
        over[p["mask"] > 0.5] = over[p["mask"] > 0.5] * 0.6 + tint * 0.4
    chk = Image.fromarray(over.astype(np.uint8))
    dr = ImageDraw.Draw(chk)
    for p in people:
        uv, vis, u, e = p["uv"], p["vis"], p["user"], p["entry"]
        for a, b in BONES:
            dr.line([tuple(uv[a]), tuple(uv[b])], fill=(0, 255, 255), width=3)
        for i, (x, y) in enumerate(uv):
            c = (60, 255, 60) if vis[i] >= FEET_MIN_VIS else (255, 60, 60)  # 초록 = 보임, 빨강 = 낮은 신뢰도
            dr.ellipse([x - 4, y - 4, x + 4, y + 4], fill=c)
        # 손·얼굴 인식에 쓴 영역 (노랑 = 찾음, 회색 = 못 찾음) + 결과 라벨
        for label, part in [(f"L:{u['hands']['left']['gesture']}", u["hands"]["left"]),
                            (f"R:{u['hands']['right']['gesture']}", u["hands"]["right"]),
                            (f"face:{u['face']['preset']}", u["face"])]:
            if part["crop_px"]:
                c = (255, 220, 0) if part["detected"] else (160, 160, 160)
                dr.rectangle(part["crop_px"], outline=c, width=2)
                dr.text((max(part["crop_px"][0], 0) + 3, max(part["crop_px"][1], 0) + 3), label, fill=c)
        if len(people) > 1:
            dr.rectangle(p["box"], outline=(255, 255, 255), width=1)
            dr.text((p["box"][0] + 3, p["box"][3] - 14), e["person_id"] + ("" if e["eligible"] else f" ({e['reason']})"), fill=(255, 255, 255))
        hf = u["hands"]
        print(f"{e['person_id']}{'*' if p is main_p and ok else ' '} 크기={e['height_ratio']:.2f} {e['reason'] or '대상'}  "
              f"feet_ok={u['feet']['feet_ok']}  body_height_px={u['body_height_px']}  "
              f"hands L={hf['left']['gesture']}({hf['left']['detected']}) R={hf['right']['gesture']}({hf['right']['detected']})  "
              f"heart={hf['two_hand_heart']}  face={u['face']['preset']}")
    chk.save(out_dir / "pose_check.jpg", quality=90)
    print(f"저장: {out_dir}  사람 {len(people)}명 (* = 추천 인물)")
    return listing, out_dir


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", nargs="?")
    ap.add_argument("--geo", help="micut-depth 결과 폴더 (image.jpg, spatial_info.json, depth.npy)")
    ap.add_argument("--job-id", help="BE 작업 ID (people.json에 그대로 기록)")
    args = ap.parse_args()
    if not args.image and not args.geo:
        ap.error("사진 경로 또는 --geo 폴더 필요")
    listing, _ = process(args.image, args.geo, args.job_id)
    if listing["status"] != "ok":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
