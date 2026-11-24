"""combo → pose_ref 변환기 실행과 후보 부착 (포즈 단계 역할의 임시 연결, 파이프라인용).

변환기: presets/tools/combo-to-pose/combo_to_pose.mjs (micut-presets `feat/combo-to-pose` 사본, 수정하지 않음).
작업창 엔진으로 후보 combo 를 굽고 `<out-dir>/<candidate_id>.json` 과 `index.json`(ok, ik_supported, status, notices)을
쓴다. 배치 단계는 변환기를 자동 호출하지 않는다 — 이 모듈은 파이프라인(tools/run_pipeline.py)이 포즈 단계 대신 부른다.

부착 규칙 (포즈 단계 합의 전 임시):
- 원본 후보 파일은 바꾸지 않고 사본 `pose_candidates_with_ref.json` 을 같은 폴더에 쓴다.
- `pose_ref` = 그 파일 기준 상대 경로(`poses_runtime/<cid>.json`). `pose_id` = `gen_<candidate_id>` (변환기 README 예시,
  생성 책임 미합의 → 임시).
- 변환 결과 표시는 후보에 `ik_supported`, `conversion`(ok·tool·presets_version·engine_status·notices·error)으로 남긴다.
  배치(combo.converter_status)는 `ik_supported: false` / `conversion.ok: false` 후보를 이유와 함께 건너뛴다.
- 변환 파일의 `converter.input_combo_sha256`(JS JSON.stringify(combo) 의 SHA-256)이 후보 combo 와 같을 때만 붙인다.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONVERTER = ROOT / "presets" / "tools" / "combo-to-pose" / "combo_to_pose.mjs"
POSE_ID_RULE = "gen_<candidate_id> (변환기 README 예시, 임시: pose_id 생성 책임 미합의)"
ATTACH_SCHEMA = "micut.pose_ref_attach/0.1 (proposal, not agreed)"


def _js_number(x) -> str:
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, int):
        return str(x)
    if not math.isfinite(x):
        return "null"
    if x == int(x) and abs(x) < 1e21:
        return str(int(x))
    s = repr(x)
    if "e" in s:  # JS: 1e-7, 1.5e+21
        m, e = s.split("e")
        e = int(e)
        s = f"{m}e{'+' if e > 0 else '-'}{abs(e)}"
    return s


def js_json(o) -> str:
    """JavaScript JSON.stringify(o) 와 같은 문자열 (변환기의 input_combo_sha256 확인용)."""
    if o is None:
        return "null"
    if isinstance(o, (bool, int, float)):
        return _js_number(o)
    if isinstance(o, str):
        return json.dumps(o, ensure_ascii=False)
    if isinstance(o, list):
        return "[" + ",".join(js_json(v) for v in o) + "]"
    if isinstance(o, dict):
        return "{" + ",".join(f"{json.dumps(str(k), ensure_ascii=False)}:{js_json(v)}" for k, v in o.items()) + "}"
    raise TypeError(type(o))


def combo_js_sha256(combo) -> str:
    return hashlib.sha256(js_json(combo).encode("utf-8")).hexdigest()


def converter_ready() -> dict:
    nm = CONVERTER.parent / "node_modules"
    problems = []
    if not CONVERTER.is_file():
        problems.append(f"변환기 없음: {CONVERTER}")
    if not (nm / "three").is_dir() or not (nm / "playwright").is_dir():
        problems.append(f"{CONVERTER.parent} 에서 npm install 필요 (node_modules 없음)")
    if shutil.which("node") is None:
        problems.append("node 없음")
    return {"ok": not problems, "problems": problems, "converter": str(CONVERTER)}


def run_converter(candidates: Path, model: Path, out_dir: Path, convert_registered: bool = True,
                  preview: bool = False, timeout: float = 900) -> dict:
    """변환기 실행. 반환: exit(0 전부 성공 / 1 입력·설정 오류 / 2 일부 실패), index(index.json), log."""
    ready = converter_ready()
    if not ready["ok"]:
        return {"exit": None, "index": None, "log": "; ".join(ready["problems"]), "ready": ready}
    cmd = ["node", str(CONVERTER), "--candidates", str(candidates), "--model", str(model), "--out-dir", str(out_dir)]
    if convert_registered:
        cmd.append("--all")  # 등록 이름(combo_ref)이 있어도 후보 combo 가 등록 파일과 다를 수 있어 그대로 굽는다
    if preview:
        cmd += ["--preview", "1"]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    idx_f = Path(out_dir) / "index.json"
    index = json.loads(idx_f.read_text(encoding="utf-8")) if idx_f.is_file() and r.returncode in (0, 2) else None
    return {"exit": r.returncode, "index": index, "log": (r.stdout + r.stderr)[-4000:], "command": cmd}


def attach(doc: dict, index: dict | None, runtime_dir: Path, base_dir: Path) -> tuple[dict, dict]:
    """변환 결과를 후보 사본에 붙인다. 반환: (새 문서, 후보별 보고). 원본 doc 는 바꾸지 않는다."""
    out = copy.deepcopy(doc)
    conv = {r.get("candidate_id"): r for r in (index or {}).get("converted", [])}
    skipped = {r.get("candidate_id"): r.get("reason") for r in (index or {}).get("skipped", [])}
    report = {}
    for c in out.get("candidates", []):
        cid = c.get("candidate_id")
        r = conv.get(cid)
        rec = {"attached": False, "reasons": []}
        if r is None:
            rec["reasons"].append("NOT_CONVERTED" if index is not None else "CONVERTER_NOT_RUN")
            rec["converter_skip_reason"] = skipped.get(cid)
            report[cid] = rec
            continue
        c["conversion"] = {"ok": bool(r.get("ok")), "tool": (index or {}).get("tool"),
                           "presets_version": (index or {}).get("presets_version"),
                           "engine_status": r.get("status"), "notices": r.get("notices"), "error": r.get("error")}
        if not r.get("ok"):
            rec["reasons"].append("CONVERSION_FAILED")
            report[cid] = rec
            continue
        c["ik_supported"] = bool(r.get("ik_supported"))
        if not c["ik_supported"]:
            rec["reasons"].append("IK_UNSUPPORTED_BY_CONVERTER")
            rec["base"] = r.get("base")
            report[cid] = rec
            continue
        f = Path(runtime_dir) / r["file"]
        if not f.is_file():
            rec["reasons"].append("CONVERTED_FILE_MISSING")
            c["conversion"]["ok"] = False
            report[cid] = rec
            continue
        body = f.read_bytes()
        entry = json.loads(body.decode("utf-8-sig"))
        want = (entry.get("converter") or {}).get("input_combo_sha256")
        got = combo_js_sha256(c.get("combo"))
        rec.update(file_sha256=hashlib.sha256(body).hexdigest(), input_combo_sha256=want, candidate_combo_sha256=got)
        if want != got:
            rec["reasons"].append("CONVERTED_COMBO_MISMATCH")  # 다른 조합으로 구운 파일을 붙이지 않는다
            c["conversion"]["ok"] = False
            c["conversion"]["error"] = "converter input_combo_sha256 != candidate combo"
            report[cid] = rec
            continue
        c["pose_ref"] = Path(f).resolve().relative_to(Path(base_dir).resolve()).as_posix()
        c["pose_id"] = f"gen_{cid}"
        rec.update(attached=True, pose_ref=c["pose_ref"], pose_id=c["pose_id"], base=r.get("base"),
                   engine_status=r.get("status"))
        report[cid] = rec
    out["_pose_ref_attach"] = {
        "schema": ATTACH_SCHEMA, "note": "파이프라인이 포즈 단계 대신 붙인 사본. 포즈 단계의 실제 출력 아님",
        "pose_id_rule": POSE_ID_RULE, "pose_ref_base": "이 파일이 있는 폴더",
        "converter": {k: (index or {}).get(k) for k in ("tool", "presets_version", "model_sha256")},
        "candidate_preset_library_version": doc.get("preset_library_version"),
        "preset_version_differs": (index or {}).get("presets_version") not in (None, doc.get("preset_library_version")),
        "report": report}
    return out, report
