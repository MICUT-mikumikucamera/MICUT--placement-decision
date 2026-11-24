"""combo → pose_ref 변환기 연결 (micut_place/pose_convert.py)과 파이프라인 재선택 순서 (tools/run_pipeline.py).

변환기 index.json·변환 파일은 이 파일에서 만든 합성값이다. 실제 변환기 실행 테스트는 VRM 모델과
presets/tools/combo-to-pose/node_modules 가 있을 때만 돈다.
"""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

from micut_place import combo as CB
from micut_place import pose_convert as PC

ROOT = Path(__file__).resolve().parents[1]
POSE = ROOT / "data" / "chair2_v5_pose" / "pose_candidates.json"
MODEL = next((ROOT / "model").glob("*.vrm"), None) if (ROOT / "model").is_dir() else None


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def fake_run(tmp_path, results, cands=None):
    """합성 변환 결과: results = {cid: dict(ok, ik_supported, base, combo_override?)}."""
    doc = {"preset_library_version": "0.6.0", "candidates": cands or [
        {"candidate_id": cid, "combo": {"schema": "micut-pose-combo/0.6", "base": {"id": "B01", "params": {}},
                                        "arms": {"right": {"id": "A03", "params": {"side": 0.04, "elbow": -20.0}}}}}
        for cid in results]}
    rt = tmp_path / "poses_runtime"
    rt.mkdir()
    conv = []
    for c in doc["candidates"]:
        r = results[c["candidate_id"]]
        rec = {"candidate_id": c["candidate_id"], "ok": r.get("ok", True)}
        if rec["ok"]:
            combo = r.get("combo_override", c["combo"])
            entry = {"name": "x", "combo": combo, "converter": {"input_combo_sha256": PC.combo_js_sha256(combo)}}
            if not r.get("no_file"):
                (rt / f"{c['candidate_id']}.json").write_text(json.dumps(entry), encoding="utf-8")
            rec.update(file=f"{c['candidate_id']}.json", base=r.get("base", "B01"),
                       ik_supported=r.get("ik_supported", True), status="수치 검사 통과", notices=[])
        else:
            rec["error"] = "apply failed"
        conv.append(rec)
    index = {"tool": "micut-presets/tools/combo-to-pose 1.0", "presets_version": "0.6.5", "converted": conv,
             "skipped": []}
    return doc, index, rt


def test_js_json_matches_javascript_number_format():
    assert PC.js_json({"a": 1.0, "b": -20.0, "c": 0.04, "d": 1e-7, "e": [True, None, "미쿠"]}) == \
        '{"a":1,"b":-20,"c":0.04,"d":1e-7,"e":[true,null,"미쿠"]}'


def test_attach_relative_pose_ref_and_temp_pose_id(tmp_path):
    doc, index, rt = fake_run(tmp_path, {"c1": {}})
    orig = copy.deepcopy(doc)
    new, rep = PC.attach(doc, index, rt, tmp_path)
    c = new["candidates"][0]
    assert doc == orig  # 원본 불변
    assert c["pose_ref"] == "poses_runtime/c1.json" and c["pose_id"] == "gen_c1"
    assert c["ik_supported"] is True and c["conversion"]["ok"] is True
    assert rep["c1"]["file_sha256"] == hashlib.sha256((rt / "c1.json").read_bytes()).hexdigest()
    meta = new["_pose_ref_attach"]
    assert "임시" in meta["pose_id_rule"] and meta["preset_version_differs"] is True
    assert CB.converter_status(c)["reasons"] == []


@pytest.mark.parametrize("res, reason, cls_reason", [
    ({"ok": False}, "CONVERSION_FAILED", "CONVERSION_FAILED"),
    ({"ik_supported": False, "base": "B08"}, "IK_UNSUPPORTED_BY_CONVERTER", "IK_UNSUPPORTED_BY_CONVERTER"),
    ({"no_file": True}, "CONVERTED_FILE_MISSING", "CONVERSION_FAILED"),
    ({"combo_override": {"schema": "micut-pose-combo/0.6", "base": {"id": "B02"}}}, "CONVERTED_COMBO_MISMATCH",
     "CONVERSION_FAILED"),
])
def test_attach_skips_failed_or_unsupported_and_records_reason(tmp_path, res, reason, cls_reason):
    doc, index, rt = fake_run(tmp_path, {"c1": res})
    new, rep = PC.attach(doc, index, rt, tmp_path)
    c = new["candidates"][0]
    assert rep["c1"]["attached"] is False and reason in rep["c1"]["reasons"]
    assert "pose_ref" not in c and "pose_id" not in c
    assert cls_reason in CB.converter_status(c)["reasons"]  # 배치 분류에서 이유와 함께 제외


def test_attach_without_converter_index(tmp_path):
    doc, _, rt = fake_run(tmp_path, {"c1": {}})
    new, rep = PC.attach(doc, None, rt, tmp_path)
    assert rep["c1"]["reasons"] == ["CONVERTER_NOT_RUN"] and "conversion" not in new["candidates"][0]


def test_render_queue_moves_to_next_option_until_pass(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    import run_pipeline as RP
    verdicts = iter([{"verdict": "fail", "fails": ["FRAMING_FAIL"]}, {"verdict": "unknown", "unknown": ["X"]},
                     {"verdict": "pass_checked", "fails": [], "unknown": []}, {"verdict": "pass_checked"}])
    calls = []

    def fn(n, cid, ri, why):
        calls.append(cid)
        return {"dir": str(tmp_path / str(n)), "render_exit": 0, "verification": next(verdicts)}
    q = [("p|a", tmp_path, "selected"), ("p|b", tmp_path, "option rank 1"), ("p|c", tmp_path, "option rank 2"),
         ("p|d", tmp_path, "option rank 3")]
    att, acc = RP.render_queue(q, fn, 4)
    assert calls == ["p|a", "p|b", "p|c"] and acc["combo_id"] == "p|c"
    assert [x["verdict"] for x in att] == ["fail", "unknown", "pass_checked"]
    verdicts = iter([{"verdict": "fail"}] * 5)
    att, acc = RP.render_queue(q, fn, 2)
    assert acc is None and len(att) == 2  # 상한까지만, 억지로 고르지 않음


@pytest.mark.skipif(MODEL is None or not PC.converter_ready()["ok"] or not POSE.is_file(),
                    reason="VRM 모델 또는 변환기 node_modules 없음")
def test_real_converter_output_matches_candidate_combo(tmp_path):
    """실제 변환기(작업창 엔진) 실행: 후보 combo 의 JS 해시가 변환 파일 기록과 같고 IK 입력 검사를 통과한다."""
    doc = load(POSE)
    doc["candidates"] = [c for c in doc["candidates"] if c["candidate_id"] == "c1"]
    src = tmp_path / "pose_candidates.json"
    src.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    r = PC.run_converter(src, MODEL, tmp_path / "poses_runtime")
    assert r["exit"] == 0, r["log"]
    new, rep = PC.attach(doc, r["index"], tmp_path / "poses_runtime", tmp_path)
    assert rep["c1"]["attached"] and rep["c1"]["input_combo_sha256"] == rep["c1"]["candidate_combo_sha256"]
    from micut_place import pose_source as PS
    chk = PS.run_checker(["poses", str(ROOT / "poses"), str(tmp_path / "poses_runtime" / "c1.json")])
    assert chk["results"][0]["ok"] and chk["results"][0]["base"] == "B01"
