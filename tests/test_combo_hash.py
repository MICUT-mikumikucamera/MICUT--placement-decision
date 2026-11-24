"""combo 해시 규칙(제안) — tests/fixtures/combo_hash_vectors.json 재현. Node 쪽은 tests/combo_hash.test.mjs."""
import json
import math
from pathlib import Path

import pytest

from micut_place import combo_hash as CH

VEC = json.loads((Path(__file__).parent / "fixtures" / "combo_hash_vectors.json").read_text(encoding="utf-8"))
BY_NAME = {v["name"]: v for v in VEC["vectors"]}


def test_rule_is_marked_proposal():
    assert "proposal" in VEC["rule"] and VEC["rule"] == CH.RULE
    assert VEC["excluded_top_level"] == list(CH.EXCLUDED_TOP_LEVEL)


@pytest.mark.parametrize("v", VEC["vectors"], ids=lambda v: v["name"])
def test_vector_reproduces(v):
    combo = json.loads(v["json_text"].lstrip("﻿"))
    assert CH.combo_canonical(combo) == v["expected_canonical"]
    assert CH.combo_sha256_from_text(v["json_text"]) == v["expected_sha256"]
    if v["same_hash_as"]:
        assert v["expected_sha256"] == BY_NAME[v["same_hash_as"]]["expected_sha256"]


def test_different_pose_values_give_different_hashes():
    groups = {}
    for v in VEC["vectors"]:
        groups.setdefault(v["same_hash_as"] or v["name"], set()).add(v["expected_sha256"])
    assert all(len(h) == 1 for h in groups.values())                      # 같은 입력 → 같은 해시
    roots = [next(iter(h)) for h in groups.values()]
    assert len(roots) == len(set(roots))                                  # 값이 다르면 다른 해시


@pytest.mark.parametrize("x, s", [(1.0, "1"), (0.1, "0.1"), (-0.0, "0"), (1e-7, "1e-7"), (1e21, "1e+21"),
                                  (1e20, "100000000000000000000"), (1.5e-6, "0.0000015"), (123.456, "123.456"),
                                  (2 ** 53, "9007199254740992"), (5e-324, "5e-324")])
def test_es_number(x, s):
    assert CH.es_number(x) == s


@pytest.mark.parametrize("bad", [math.nan, math.inf, 2 ** 53 + 1, {"\ud800": 1}, {1: 2}, b"x"])
def test_rejects_non_canonical_values(bad):
    with pytest.raises(CH.CanonError):
        CH.canonical_json(bad if isinstance(bad, (dict, bytes)) else {"v": bad})
