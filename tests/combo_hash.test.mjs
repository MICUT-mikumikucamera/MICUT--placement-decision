// combo 해시 규칙(제안, micut_place/combo_hash.py)을 JS 로 따로 구현해 같은 벡터가 나오는지 확인한다.
// 등록 포즈를 가져오는 쪽(tools/import_presets.mjs)이 JS 로 해시를 계산해도 배치 쪽과 같아야 하기 때문.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { createHash } from "node:crypto";

const VEC = JSON.parse(fs.readFileSync(new URL("./fixtures/combo_hash_vectors.json", import.meta.url), "utf8"));

// JCS 방식: 키 UTF-16 정렬(JS 기본 정렬), 공백 없음, 숫자·문자열은 JSON.stringify 표기.
function canon(v) {
  if (Array.isArray(v)) return `[${v.map(canon).join(",")}]`;
  if (v && typeof v === "object")
    return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canon(v[k])}`).join(",")}}`;
  if (typeof v === "number" && !Number.isFinite(v)) throw Error("non-finite number");
  return JSON.stringify(v);
}
const comboCanon = (c) =>
  canon(Object.fromEntries(Object.entries(c).filter(([k]) => !VEC.excluded_top_level.includes(k))));

test("combo hash vectors match an independent JS canonicaliser", () => {
  for (const v of VEC.vectors) {
    const combo = JSON.parse(v.json_text.replace(/^﻿/, ""));
    const c = comboCanon(combo);
    assert.equal(c, v.expected_canonical, v.name);
    assert.equal(createHash("sha256").update(c, "utf8").digest("hex"), v.expected_sha256, v.name);
  }
});
