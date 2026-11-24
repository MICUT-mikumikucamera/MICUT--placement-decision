"""여러 명 인식 검증. 실행: .venv\\Scripts\\python tests/test_people.py
공개 예제 사진(photos/mp_pose.jpg, MediaPipe 샘플) 속 사람을 잘라 큰 것·작은 것 두 개로 이어 붙인 사진을 만들어
pose.py를 돌리고, 인물 목록(people.json)·인물별 파일·마스크가 문서(docs/pose_json.md)와 맞는지 확인.
"""
import json, subprocess, sys
from pathlib import Path

import numpy as np
import sys; sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 저장소 루트의 모듈(pose)을 불러옴
from PIL import Image, ImageOps

SRC = Path("photos/mp_pose.jpg")
if not SRC.exists():
    raise SystemExit(f"{SRC} 없음 (MediaPipe 포즈 샘플 사진을 photos/에 넣고 실행)")
PERSON = (221, 199, 797, 667)   # 사진 속 사람 범위(px)
SMALL = 0.7                   # 두 번째 사람 크기 비율

a = Image.open(SRC).convert("RGB").crop(PERSON)
b = ImageOps.mirror(a)
b = b.resize((round(b.width * SMALL), round(b.height * SMALL)))
canvas = Image.new("RGB", (a.width + b.width + 40, a.height), (128, 128, 128))
canvas.paste(b, (0, a.height - b.height))          # 작은 사람을 왼쪽에: 순서가 위치가 아니라 크기로 정해지는지 확인
canvas.paste(a, (b.width + 40, 0))
photo = Path("photos/_test_two_people.jpg")
canvas.save(photo, quality=92)

r = subprocess.run([sys.executable, "pose.py", str(photo), "--job-id", "j_test"], capture_output=True, text=True, encoding="utf-8")
assert r.returncode == 0, r.stderr[-2000:]
out = Path("out") / photo.stem
people = json.loads((out / "people.json").read_text(encoding="utf-8"))
example = json.loads(Path("examples/people.example.json").read_text(encoding="utf-8"))

assert set(people) == set(example) and people["schema_version"] == "micut.people/0.1" and people["job_id"] == "j_test"
assert people["status"] == "ok" and people["image"] == {"width": canvas.width, "height": canvas.height}
ps = people["people"]
assert len(ps) == 2, f"2명이어야 하는데 {len(ps)}명"
assert [p["person_id"] for p in ps] == ["p0", "p1"]
assert all(set(p) == set(example["people"][0]) for p in ps)
assert ps[0]["height_ratio"] > ps[1]["height_ratio"], "큰 사람이 p0"
assert abs(ps[1]["height_ratio"] / ps[0]["height_ratio"] - SMALL) < 0.08, (ps[0]["height_ratio"], ps[1]["height_ratio"])
cx = [(p["bbox_norm"][0] + p["bbox_norm"][2]) / 2 for p in ps]
assert cx[0] > 0.5 > cx[1], f"큰 사람은 오른쪽, 작은 사람은 왼쪽에 붙였음: {cx}"
assert all(0 <= v <= 1 for p in ps for v in p["bbox_norm"])
assert all(p["eligible"] and p["reason"] is None for p in ps) and people["recommended_person_id"] == "p0"

mask = np.asarray(Image.open(out / "people_mask.png"))
assert set(np.unique(mask)) == {0, 1, 2}, np.unique(mask)
for i, p in enumerate(ps):
    ys, xs = np.where(mask == i + 1)
    h, w = mask.shape
    box = [xs.min() / w, ys.min() / h, (xs.max() + 1) / w, (ys.max() + 1) / h]
    assert np.allclose(box, p["bbox_norm"], atol=0.01), (box, p["bbox_norm"])   # 마스크 번호 ↔ 인물 번호
    detail = json.loads((out / p["pose_ref"]).read_text(encoding="utf-8"))
    assert detail["person_id"] == p["person_id"] and detail["mask_value"] == i + 1 and len(detail["joints"]) == 33

info = json.loads((out / "pose_info.json").read_text(encoding="utf-8"))
assert info["person_id"] == "p0" and info["user"]["joints"] == json.loads((out / "people/p0.json").read_text(encoding="utf-8"))["joints"]

# 포즈 후보가 인물별로 만들어지는지
for pid in ("p0", "p1"):
    r = subprocess.run([sys.executable, "candidates.py", str(out), "--person", pid], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-2000:]
    c = json.loads((out / "pose_candidates.json").read_text(encoding="utf-8"))
    assert c["person"] == {"person_id": pid, "mode": "human"} and c["candidates"][0]["source"] == "human"

# 사람 없는 사진
empty = Path("photos/_test_no_person.jpg")
Image.new("RGB", (640, 480), (90, 120, 90)).save(empty)
r = subprocess.run([sys.executable, "pose.py", str(empty)], capture_output=True, text=True, encoding="utf-8")
none = json.loads((Path("out") / empty.stem / "people.json").read_text(encoding="utf-8"))
assert r.returncode == 1 and none["status"] == "no_person" and none["people"] == [] and none["recommended_person_id"] is None
print(f"통과: 2명 인식(p0 {ps[0]['height_ratio']}, p1 {ps[1]['height_ratio']}), 마스크 번호, 인물별 파일·후보, 사람 없음 처리")

# 나란히 서거나 붙어 선 사람(공개 사진, tools/fetch_photos.py로 받음): 가리고 다시 찾기로 전원이 나오고, 바위를 사람으로 더하지 않음
CROWD = {"pub_LfZ3hHVO9q8": 3, "pub_SnCm_7QqPNk": 2, "pub_qBwV3-33gok": 1}
if all(Path(f"photos/{n}.jpg").exists() for n in CROWD):
    import pose
    for n, want in CROWD.items():
        got = len(pose.process(f"photos/{n}.jpg", out_dir=Path("out") / "_test_crowd")[0]["people"])
        assert got == want, f"{n}: {got}명 (기대 {want}명)"
    print("통과: 나란히 선 3명, 붙어 선 2명, 1명 사진에서 추가 오탐 없음")
else:
    print("건너뜀: 여러 명 공개 사진 없음 (tools/fetch_photos.py)")
