"""사진 배경 → 장면 태그. 두 가지를 합침.

1) 사진 내용(CLIP 제로샷): indoor/outdoor, night, sea, sky, stage. 문장 표 = data/scene_prompts.json.
   원본 사진이 있는 1단계(run_human.py --stage people)에서 계산해 결과 폴더의 scene_content.json에 저장.
   torch·open_clip이 없거나 모델을 못 읽으면 태그 없이 진행(scene_content.json의 error에 기록). 실패로 보지 않음.
2) 기하 결과(규칙, 임시): 좌석 후보(테이블 상판 제외)가 있으면 seat, 기댈 수 있는 벽 면이 있으면 wall,
   소파·의자·테이블이 탐지되면 indoor(사진 내용으로 실내/실외를 정했으면 그쪽을 따름).

쓰는 곳: candidates.py (from_song, from_scene). 태그 이름은 data/song_poses.json의 tag_vocabulary와 맞출 것.
수동 태그는 candidates.py --tags sea 처럼 더할 수 있음(자동 태그에 합쳐짐).
"""
import json
from pathlib import Path

HERE = Path(__file__).parent
PROMPTS = json.loads((HERE / "data" / "scene_prompts.json").read_text(encoding="utf-8"))
CLIP_DIR = HERE / "models" / "clip"   # 모델 내려받는 곳(약 600MB, 처음 한 번)
CONTENT_FILE = "scene_content.json"
INDOOR_LABELS = {"sofa", "chair", "table"}
PLACE = {"indoor", "outdoor"}
_CLIP = {}


def clip():
    """(model, preprocess, 그룹별 라벨 문장 임베딩) — 프로세스에서 한 번만 읽음."""
    if not _CLIP:
        import open_clip, torch
        m = PROMPTS["model"]
        model, _, prep = open_clip.create_model_and_transforms(m["name"], pretrained=m["pretrained"], cache_dir=str(CLIP_DIR))
        model.eval()
        tok = open_clip.get_tokenizer(m["name"])
        text = {}
        with torch.no_grad():
            for g, spec in PROMPTS["groups"].items():
                rows = []
                for sentences in spec["labels"].values():
                    e = model.encode_text(tok(sentences))
                    e = (e / e.norm(dim=-1, keepdim=True)).mean(0)
                    rows.append(e / e.norm())
                text[g] = torch.stack(rows)
        _CLIP.update(model=model, prep=prep, text=text, torch=torch)
    return _CLIP


def content_tags(img):
    """PIL 사진(세운 것) → {"tags": [...], "probs": {그룹: {라벨: 확률}}, "error": None}."""
    try:
        c = clip()
        torch = c["torch"]
        with torch.no_grad():
            v = c["model"].encode_image(c["prep"](img).unsqueeze(0))
            v = v / v.norm(dim=-1, keepdim=True)
            tags, probs = [], {}
            for g, spec in PROMPTS["groups"].items():
                p = (100.0 * v @ c["text"][g].T).softmax(-1)[0].tolist()
                labels = list(spec["labels"])
                probs[g] = {l: round(x, 3) for l, x in zip(labels, p)}
                best = labels[max(range(len(p)), key=p.__getitem__)]
                if best in spec["emit"] and max(p) >= spec["min_prob"]:
                    tags.append(best)
        return {"tags": sorted(tags), "probs": probs, "model": PROMPTS["model"], "error": None}
    except Exception as e:  # 태그는 보조 정보 → 실패해도 후보 생성은 계속
        return {"tags": [], "probs": {}, "model": PROMPTS["model"], "error": f"{type(e).__name__}: {e}"}


def write_content(out_dir, img):
    """1단계에서 호출: 사진 내용 태그를 결과 폴더에 저장. 반환 = 저장한 내용."""
    r = content_tags(img)
    (Path(out_dir) / CONTENT_FILE).write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    return r


def tags_for(out_dir, geo_dir=None):
    """out_dir = 1단계 결과 폴더(scene_content.json이 있으면 사용), geo_dir = 기하 결과 폴더(없으면 기하 태그 없음).
    반환: 태그 문자열 목록."""
    f = Path(out_dir) / CONTENT_FILE if out_dir else None
    tags = set(json.loads(f.read_text(encoding="utf-8"))["tags"]) if f and f.exists() else set()
    if not geo_dir:
        return sorted(tags)
    info = json.loads((Path(geo_dir) / "spatial_info.json").read_text(encoding="utf-8"))
    if any(s.get("on_object") != "table" for s in (info.get("candidates") or {}).get("seats", [])):
        tags.add("seat")
    if any(s.get("kind") == "wall" for s in info.get("surfaces") or []):
        tags.add("wall")
    if not tags & PLACE and INDOOR_LABELS & {o.get("label") for o in info.get("objects") or []}:
        tags.add("indoor")
    return sorted(tags)
