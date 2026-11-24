"""(뼈대) 인식 평가: 라벨 파일과 pose.py 결과를 비교해 탐지율과 판정 정확도를 따로 출력.

사용: .venv\\Scripts\\python tools/eval.py data/labels.csv [--split test]
  먼저 사진마다 pose.py를 돌려 out/<사진 이름>/ 결과가 있어야 함 (없는 사진은 '결과 없음'으로 셈).
라벨 형식: data/labels.example.csv 참고. 빈 칸 = 모름(채점 제외), none = 그 손동작·하트가 없음.
  split: tune = 기준값 조절에 쓴 사진, test = 마지막에 한 번만 채점할 사진. 정확도 근거는 test만.
  여러 명 사진은 지금 '사람 수'만 채점하고 손·표정은 추천 인물(pose_info.json) 기준 → 인물별 라벨은 남은 일.
남은 일: 인물별 라벨(p0, p1 …) 채점, 포즈 후보(팔 프리셋) 정답 라벨, 결과를 파일로 저장해 변경 전후 비교.
"""
import argparse, csv, json
from collections import Counter
from pathlib import Path


def norm(v):
    return None if v in ("none", "None") else v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("labels")
    ap.add_argument("--split", help="tune 또는 test만 채점")
    ap.add_argument("--out", default="out")
    a = ap.parse_args()
    rows = [r for r in csv.DictReader(l for l in open(a.labels, encoding="utf-8-sig") if not l.startswith("#"))
            if not a.split or r["split"] == a.split]
    n, wrong = Counter(), []
    for r in rows:
        d = Path(a.out) / Path(r["photo"]).stem
        if not (d / "people.json").exists():
            n["결과 없음"] += 1
            continue
        people = json.loads((d / "people.json").read_text(encoding="utf-8"))["people"]
        user = json.loads((d / "pose_info.json").read_text(encoding="utf-8"))["user"]
        if r["people"]:
            want = int(r["people"])
            n["사람 수 라벨"] += 1
            n["사람 수 일치"] += len(people) == want
            if want > 0:
                n["사람 있는 사진"] += 1
                n["사람 탐지"] += len(people) > 0
            elif people:
                wrong.append((r["photo"], "사람 없는 사진에서 탐지", len(people)))
        if not user:
            continue
        for side in ("left", "right"):
            if r[side] == "":
                continue
            hand = user["hands"][side]
            if norm(r[side]) is not None:  # 손동작이 있는 손: 찾았는지 → 맞혔는지
                n["손동작 라벨"] += 1
                n["손 탐지"] += hand["detected"]
            if hand["detected"]:
                n["판정한 손"] += 1
                n["손동작 정답"] += hand["gesture"] == norm(r[side])
                if hand["gesture"] != norm(r[side]):
                    wrong.append((r["photo"], side, f"정답 {r[side]} / 결과 {hand['gesture']}"))
        if r["heart"] != "":
            n["하트 라벨"] += 1
            n["하트 정답"] += user["hands"]["two_hand_heart"] == (r["heart"] == "1")
        if r["face"] != "" and user["face"]["detected"]:
            n["판정한 얼굴"] += 1
            n["표정 정답"] += user["face"]["preset"] == r["face"]
            if user["face"]["preset"] != r["face"]:
                wrong.append((r["photo"], "face", f"정답 {r['face']} / 결과 {user['face']['preset']}"))

    rate = lambda hit, total: f"{n[hit]}/{n[total]}" + (f" = {n[hit] / n[total]:.0%}" if n[total] else "")
    print(f"사진 {len(rows)}장" + (f" (split={a.split})" if a.split else "") + f", 결과 없음 {n['결과 없음']}장")
    print("탐지율   사람:", rate("사람 탐지", "사람 있는 사진"), " 사람 수 일치:", rate("사람 수 일치", "사람 수 라벨"),
          " 손(손동작 있는 손):", rate("손 탐지", "손동작 라벨"))
    print("판정 정확도(찾은 것 중)   손동작:", rate("손동작 정답", "판정한 손"), " 표정:", rate("표정 정답", "판정한 얼굴"),
          " 양손 하트:", rate("하트 정답", "하트 라벨"))
    if n["판정한 손"] >= 10 and n["손동작 정답"] == n["판정한 손"]:
        print(f"  (전부 맞아도 실제 오류율 상한은 약 3/n = {3 / n['판정한 손']:.0%})")
    for w in wrong:
        print("  틀림:", *w)


if __name__ == "__main__":
    main()
