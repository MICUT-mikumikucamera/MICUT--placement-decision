"""사진 1장 → 인물 목록 + 미쿠 포즈 후보 + 확인 그림. 파이프라인에서 부르는 한 줄 실행.

두 단계로 나눠 부를 수 있음 (앱에서 따라 할 사람을 고르는 흐름, docs/pose_json.md "실행 방법과 종료 코드"):
  1단계 --stage people     : 인식만. people.json, people/pN.json, people_mask.png, pose_info.json, pose_check.jpg,
                             scene_content.json(사진 내용 태그)
  2단계 --stage candidates : 1단계 결과 폴더(--out 같은 폴더)로 후보만. --person pN 또는 --solo. 인식을 다시 하지 않음
  --stage all(기본)        : 두 단계를 한 번에(추천 인물 자동 선택)
사용:
  .venv\Scripts\python run_human.py --stage people --photo 사진.jpg --out <결과 폴더> [--geo <기하 결과 폴더>] [--job-id ID]
  .venv\Scripts\python run_human.py --stage candidates --out <결과 폴더> (--person p0 | --solo) [--geo <기하 결과 폴더>] [--job-id ID]
  .venv\Scripts\python run_human.py --photo 사진.jpg --out <결과 폴더> [--geo …] [--job-id ID]
  옵션: --mirror(좌우 반전) --tags sea(장면 태그 수동)
종료 코드:
  0 = 성공. people: 사람이 없어도 0(people.json의 status가 "no_person"). candidates·all: 후보 1개 이상
  2 = 후보 없음(NO_SUPPORT: 서거나 앉을 곳을 못 찾음). pose_candidates.json의 failure에 기록
  1 = 그 밖의 오류(파일 없음, 없는 인물, 사진과 기하 결과의 크기 불일치, 인식 처리 실패 등). 오류 내용은 표준 오류로
마지막 출력 줄:
  people     : RESULT people=<status> count=<인원> recommended=<추천 인물 또는 none>
  candidates·all: RESULT people=<status> person=<참고 인물 또는 none> candidates=<개수> failure=<코드 또는 none>
"""
import argparse, json
from pathlib import Path

from PIL import Image, ImageOps

import candidates
import pose
import preview
import scene_tags


def detect_people(photo, out, geo=None, job_id=None):
    """1단계: 사람 인식 + 사진 내용 태그(scene_content.json, 2단계 후보에 씀). 반환 people.json 내용."""
    listing = pose.process(photo, geo, job_id, out)[0]
    src = Image.open(photo) if photo else Image.open(Path(geo) / "image.jpg")
    scene_tags.write_content(out, ImageOps.exif_transpose(src).convert("RGB"))
    return listing


def make_candidates(out, geo=None, job_id=None, person=None, solo=False, mirror=False, tags=None):
    """2단계: 1단계 결과 폴더로 후보 생성 + 확인 그림. 반환 pose_candidates.json 내용.
    person = 사용자가 고른 인물(없으면 추천 인물), solo = 따라하지 않음."""
    if person and not solo:
        ids = [p["person_id"] for p in json.loads((Path(out) / "people.json").read_text(encoding="utf-8"))["people"]]
        if person not in ids:
            raise ValueError(f"없는 인물 {person} (people.json: {ids})")
    result = candidates.run(out, geo, person, solo, mirror, tags, job_id)
    preview.write_check(out)
    return result


def run(photo, out, geo=None, job_id=None, person=None, solo=False, mirror=False, tags=None):
    """두 단계를 한 번에. 반환 (people.json 내용, pose_candidates.json 내용). 같은 프로세스에서 여러 번 부르면 모델을 다시 읽지 않음."""
    listing = detect_people(photo, out, geo, job_id)
    return listing, make_candidates(out, geo, job_id, person, solo, mirror, tags)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["all", "people", "candidates"], default="all")
    ap.add_argument("--photo", help="EXIF가 남아 있는 원본 사진 (people·all)")
    ap.add_argument("--out", required=True, help="결과 폴더 (없으면 만듦). candidates는 1단계와 같은 폴더")
    ap.add_argument("--geo", help="같은 사진의 기하 결과 폴더 (spatial_info.json, depth.npy)")
    ap.add_argument("--job-id")
    ap.add_argument("--person", help="따라 할 인물 (candidates·all). 없으면 추천 인물")
    ap.add_argument("--solo", action="store_true", help="따라하지 않음 (candidates·all)")
    ap.add_argument("--mirror", action="store_true")
    ap.add_argument("--tags", default="")
    a = ap.parse_args()
    if a.stage != "candidates" and not a.photo:
        ap.error("--photo가 필요함")
    if a.stage == "people":
        listing = detect_people(a.photo, a.out, a.geo, a.job_id)
        print(f"RESULT people={listing['status']} count={len(listing['people'])} "
              f"recommended={listing['recommended_person_id'] or 'none'}")
        return
    tags = [t for t in a.tags.split(",") if t]
    if a.stage == "all":
        listing, result = run(a.photo, a.out, a.geo, a.job_id, a.person, a.solo, a.mirror, tags)
    else:
        listing = json.loads((Path(a.out) / "people.json").read_text(encoding="utf-8"))
        result = make_candidates(a.out, a.geo, a.job_id, a.person, a.solo, a.mirror, tags)
    failure = result["failure"]
    print(f"RESULT people={listing['status']} person={(result['person'] or {}).get('person_id', 'none')} "
          f"candidates={len(result['candidates'])} failure={failure['code'] if failure else 'none'}")
    if failure:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
