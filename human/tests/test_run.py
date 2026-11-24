"""run_human.py(한 줄 실행) 검증. 실행: .venv\\Scripts\\python tests/test_run.py   (photos/mp_pose.jpg 필요)
사람 있음 / 두 단계 분리 / 사람 없음 / 지지면 없음 / 입력 오류의 종료 코드와 출력 파일, 연속 처리 시간.
"""
import json, shutil, subprocess, sys, time
from pathlib import Path

import numpy as np
from PIL import Image

SRC = Path("photos/mp_pose.jpg")
if not SRC.exists():
    raise SystemExit(f"{SRC} 없음 (MediaPipe 포즈 샘플 사진을 photos/에 넣고 실행)")
TMP = Path("out/_test_run")
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True)
FILES = ["people.json", "pose_candidates.json", "pose_candidates_check.jpg"]


def cli(*args):
    r = subprocess.run([sys.executable, "run_human.py", *map(str, args)], capture_output=True, text=True, encoding="utf-8")
    return r.returncode, (r.stdout.strip().splitlines() or [""])[-1], r.stderr


def load(d, name):
    return json.loads((d / name).read_text(encoding="utf-8"))


# 1) 사람 있음
d = TMP / "person"
code, last, err = cli("--photo", SRC, "--out", d, "--job-id", "j_test")
assert code == 0, err[-1500:]
assert last == "RESULT people=ok person=p0 candidates=5 failure=none", last
assert all((d / f).exists() for f in FILES + ["people/p0.json", "people_mask.png", "pose_info.json", "pose_check.jpg"])
assert load(d, "people.json")["job_id"] == load(d, "pose_candidates.json")["job_id"] == "j_test"
assert load(d, "pose_candidates.json")["candidates"][0]["source"] == "human"

# 1-1) 두 단계로 나눠 실행: 인식만 → (앱에서 선택) → 후보만. 한 번에 돌린 결과와 후보가 같아야 함
two = TMP / "two_stage"
code, last, err = cli("--stage", "people", "--photo", SRC, "--out", two, "--job-id", "j_test")
assert code == 0 and last == "RESULT people=ok count=1 recommended=p0", (code, last, err[-800:])
assert (two / "people.json").exists() and not (two / "pose_candidates.json").exists()
content = load(two, "scene_content.json")                 # 사진 내용 태그(CLIP): mp_pose = 바닷가 야외
assert content["error"] is None and {"outdoor", "sea"} <= set(content["tags"]), content
code, last, err = cli("--stage", "candidates", "--out", two, "--person", "p0", "--job-id", "j_test")
assert code == 0 and last == "RESULT people=ok person=p0 candidates=5 failure=none", (code, last, err[-800:])
assert load(two, "pose_candidates.json") == load(d, "pose_candidates.json"), "나눠 돌린 후보가 한 번에 돌린 것과 다름"
assert (two / "pose_candidates_check.jpg").exists()
code, last, err = cli("--stage", "candidates", "--out", two, "--solo")
assert code == 0 and " person=none " in last, (code, last, err[-800:])
assert all(x["source"] != "human" for x in load(two, "pose_candidates.json")["candidates"])
code, _, err = cli("--stage", "candidates", "--out", two, "--person", "p3")
assert code == 1 and "없는 인물" in err, (code, err[-500:])
assert cli("--stage", "people", "--out", two)[0] != 0     # 사진 없이 1단계

# 2) 사람 없음 → 단독샷 후보, 종료 코드 0
empty = TMP / "empty.jpg"
Image.new("RGB", (768, 1024), (90, 120, 90)).save(empty)
d = TMP / "no_person"
code, last, err = cli("--photo", empty, "--out", d)
assert code == 0, err[-1500:]
assert last.startswith("RESULT people=no_person person=none candidates=") and last.endswith("failure=none"), last
c = load(d, "pose_candidates.json")
assert c["person"] is None and c["candidates"] and {x["source"] for x in c["candidates"]} <= {"scene", "preset", "song"}
assert "scene" in {x["source"] for x in c["candidates"]}, "단독샷은 부품 조합 후보가 있어야 함"
assert all((d / f).exists() for f in FILES)

# 3) 기하 결과에 지지면 없음 → 종료 코드 2
geo = TMP / "geo_none"
geo.mkdir()
shutil.copy(empty, geo / "image.jpg")
np.save(geo / "depth.npy", np.ones((1024, 768), np.float32))
(geo / "spatial_info.json").write_text(json.dumps({
    "schema_version": "geometry.v5", "image": {"file": "empty.jpg", "width": 768, "height": 1024},
    "camera": {"fx": 682.667, "fy": 682.667, "cx": 384.0, "cy": 512.0, "focal_35mm": 24.0},
    "ground_plane": None, "candidates": None}), encoding="utf-8")
d = TMP / "no_support"
code, last, err = cli("--photo", empty, "--geo", geo, "--out", d)
assert code == 2 and last.endswith("candidates=0 failure=NO_SUPPORT"), (code, last, err[-800:])
assert load(d, "pose_candidates.json")["failure"]["code"] == "NO_SUPPORT"

# 4) 입력 오류 → 종료 코드 1 (없는 사진 / 사진과 기하 결과 크기 불일치)
assert cli("--photo", TMP / "missing.jpg", "--out", TMP / "x")[0] == 1
code, _, err = cli("--photo", SRC, "--geo", geo, "--out", TMP / "x")
assert code == 1 and "크기가 다름" in err, (code, err[-500:])

# 5) 원본 사진 + 기하 결과: 카메라·바닥은 기하 값, 관절은 사진만 넣었을 때와 같음
real = Path("ref/MICUT--placement-decision-data")
if real.exists():
    d = TMP / "with_geo"
    code, last, err = cli("--photo", real / "image.jpg", "--geo", real, "--out", d)
    assert code == 0 and "people=no_person" in last, (code, last, err[-800:])     # sample1에는 사람이 없음
    assert load(d, "pose_info.json")["camera"]["fx"] == round(load(real, "spatial_info.json")["camera"]["fx"], 3)
    assert load(d, "pose_candidates.json")["scene"]["source"] != "assumed_floor"

# 6) 같은 프로세스에서 연속 처리: 모델을 한 번만 읽음
import sys; sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 저장소 루트의 모듈(pose, candidates …)을 불러옴
import run_human
times = []
for i in range(3):
    t = time.perf_counter()
    run_human.run(SRC, TMP / f"seq{i}")
    times.append(time.perf_counter() - t)
assert load(TMP / "seq0", "people/p0.json") == load(TMP / "seq2", "people/p0.json"), "연속 처리 결과가 달라지면 안 됨"
assert max(times[1:]) < times[0] and max(times[1:]) < 1.5, times
print(f"통과: 사람 있음 0 / 두 단계 분리 / 사람 없음 0(단독샷) / 지지면 없음 2 / 입력 오류 1, 연속 처리 {times[0]:.2f}s → {times[1]:.2f}s, {times[2]:.2f}s")
shutil.rmtree(TMP)
