"""규칙을 고칠 때 쓰는 점검 도구: 고치기 전후 비교표, 사진과 후보를 나란히 놓은 모음 그림.

사용 (먼저 run_human.py로 out/<이름>/ 결과가 있어야 함):
  .venv\\Scripts\\python tools/review.py table [이름 ...] > before.txt     # 사진별 따라하기 결과 한 줄씩. 고친 뒤 다시 뽑아 diff
  .venv\\Scripts\\python tools/review.py sheet 모음.jpg 이름 [이름 ...]      # [사진 | 첫 따라하기 후보] 모음 그림 (한 장에 12개쯤이 보기 좋음)
  .venv\\Scripts\\python tools/review.py split tune                         # docs/photo_sources.md에서 조절용(tune)/시험용(test) 이름 목록 출력
이름을 안 주면 out/ 아래 전부(table). table은 저장된 인식 결과(people/pN.json)로 후보를 **다시 계산**하므로
candidates.py만 고쳤을 때는 사진을 다시 돌릴 필요가 없음. pose.py를 고쳤으면 run_human.py부터 다시.
작업 절차는 docs/dev_guide.md.
"""
import json, re, sys
from pathlib import Path

from PIL import Image

import sys; sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 저장소 루트의 모듈(pose, candidates …)을 불러옴
import candidates as C
import preview as V

OUT = Path("out")
FLOOR = {"source": "review", "floor": True, "seats": [], "walls": [], "tags": []}


def names_all():
    return sorted(p.parent.name for p in OUT.glob("*/people.json") if not p.parent.name.startswith("_"))


def human_candidate(name):
    """저장된 인식 결과로 후보를 다시 계산해 첫 따라하기 후보를 돌려줌. 없으면 (people.json 내용, None)."""
    d = OUT / name
    listing = json.loads((d / "people.json").read_text(encoding="utf-8"))
    pid = listing["recommended_person_id"]
    if not pid:
        return listing, None
    user = json.loads((d / "people" / f"{pid}.json").read_text(encoding="utf-8"))
    cands = [c for c in C.generate(user, FLOOR, person_id=pid)["candidates"] if c["source"] == "human"]
    return listing, cands[0] if cands else None


def table(names):
    for name in names:
        listing, c = human_candidate(name)
        if c is None:
            print(f"{name:32s} 사람 {len(listing['people'])}명  따라하기 후보 없음 ({listing['status']})")
            continue
        combo = c["combo"]
        arms = "  ".join(f"{s[0].upper()} {a['id']}{json.dumps(a['params'], separators=(',', ':'))}/{combo['fingers'][s]['id']}"
                         for s, a in combo.get("arms", {}).items()) or f"coop {json.dumps(combo['coop'], separators=(',', ':'))}"
        extra = " ".join(f"{k}={json.dumps(combo[k], separators=(',', ':'))}" for k in ("torso", "head") if k in combo)
        print(f"{name:32s} 사람 {len(listing['people'])}명  {arms}  {combo['expression']['id']} {extra}  남는 차이 {c['fidelity']}  점수 {c['score']}")


def sheet(path, names, cols=3):
    tiles = []
    for name in names:
        _, c = human_candidate(name)
        if c is None:
            continue
        photo = Image.open(OUT / name / "pose_check.jpg")
        photo = photo.resize((round(photo.width * V.H / photo.height), V.H))
        tile = Image.new("RGB", (V.W * 2, V.H), (255, 255, 255))
        tile.paste(photo.crop((0, 0, V.W, V.H)) if photo.width > V.W else photo, (0, 0))   # 가로 사진은 왼쪽만 보임 → 그럴 땐 원본 확인 그림을 직접 볼 것
        lines = V.describe({**c, "candidate_id": name[:24]})
        tile.paste(V.panel(c["combo"], lines), (V.W, 0))
        tiles.append(tile)
    V.sheet(tiles, cols).save(path, quality=85)
    print(f"저장: {path} ({len(tiles)}개)")


def split(which):
    rows = re.findall(r"^\| (\S+)\.jpg \| [^|]+ \| (\w+) \|", Path("docs/photo_sources.md").read_text(encoding="utf-8"), re.M)
    print(" ".join(n for n, s in rows if s == which))


if __name__ == "__main__":
    cmd, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("", [])
    if cmd == "table":
        table(args or names_all())
    elif cmd == "sheet" and len(args) >= 2:
        sheet(args[0], args[1:])
    elif cmd == "split" and args and args[0] in ("tune", "test"):
        split(args[0])
    else:
        raise SystemExit(__doc__)
