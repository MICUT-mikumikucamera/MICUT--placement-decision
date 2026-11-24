"""출력 형식이 바뀌었을 때 예시 파일과 문서의 JSON 블록을 실제 출력으로 다시 만듦.

사용: .venv\\Scripts\\python tools/make_examples.py      (photos/mp_pose.jpg, photos/pub_oTweoxMKdkA.jpg 필요 → tools/fetch_photos.py)
바꾸는 것:
  examples/mp_pose/, examples/unsplash_v/        ← run_human.py 실제 결과 (공개 사진만. 내 사진은 올리지 않음)
  examples/pose_candidates.example.json           ← unsplash_v 관측 + 가상의 좌석 1개(높이 0.449m)를 준 결과
  docs/pose_json.md의 "보내는 JSON ②" 코드 블록  ← 위 예시와 같은 내용
examples/people.example.json은 설명용 값(작은 사람이 대상에서 빠지는 경우)이라 손으로 관리함. 필드가 바뀌면 직접 고칠 것
(tests/test_people.py가 실제 출력과 키가 같은지 검사함).
"""
import json, shutil
from pathlib import Path

import sys; sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 저장소 루트의 모듈(pose, candidates …)을 불러옴
import candidates
import run_human

HERE = Path(__file__).resolve().parent.parent
FILES = ["pose_info.json", "people.json", "scene_content.json", "pose_candidates.json", "pose_check.jpg", "pose_candidates_check.jpg"]
START = '```json\n{\n  "schema_version": "micut.pose_candidates/0.2"'


def main():
    for photo, name in (("pub_oTweoxMKdkA", "unsplash_v"), ("mp_pose", "mp_pose")):
        out = HERE / "out" / photo
        run_human.run(HERE / "photos" / f"{photo}.jpg", out)
        for f in FILES:
            shutil.copy(out / f, HERE / "examples" / name / f)

    user = json.loads((HERE / "examples" / "unsplash_v" / "pose_info.json").read_text(encoding="utf-8"))["user"]
    scene = {"source": "geometry.v5", "floor": True, "seats": [{"id": 2, "height_m": 0.449}], "walls": [], "tags": ["seat"]}
    text = json.dumps(candidates.generate(user, scene, job_id="j_20261119_a1b2c3d4e5f6", person_id="p0"), ensure_ascii=False, indent=2)
    (HERE / "examples" / "pose_candidates.example.json").write_text(text + "\n", encoding="utf-8")

    doc = HERE / "docs" / "pose_json.md"
    s = doc.read_text(encoding="utf-8")
    a = s.index(START)
    b = s.index("```", a + 10)
    doc.write_text(s[:a] + "```json\n" + text + "\n" + s[b:], encoding="utf-8")
    print("예시 2개 폴더, pose_candidates.example.json, docs/pose_json.md의 JSON ② 갱신")


if __name__ == "__main__":
    main()
