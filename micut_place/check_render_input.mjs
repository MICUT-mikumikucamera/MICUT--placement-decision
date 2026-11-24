// 배치 쪽 점검: IK(VRM) 렌더가 렌더 전에 하는 입력 검사를 렌더 없이 그대로 실행한다.
// tools/render_vrm.mjs 와 같은 함수(tools/pose_ref.mjs loadPoseRef, web/vrm_math.js validatePlacement,
// web/preset_pose.js presetFromWorkshop)를 쓰므로 IK 코드를 바꾸지 않는다. 렌더·VRM 로드는 하지 않는다.
//
//   node micut_place/check_render_input.mjs poses <registry_dir> <pose_file>...   # pose_ref 파일 변환 가능 여부
//   node micut_place/check_render_input.mjs placement <placement.json> <registry_dir>
// 결과는 stdout JSON 한 줄.
import fs from "node:fs/promises";
import path from "node:path";
import { createHash } from "node:crypto";
import { validatePlacement } from "../web/vrm_math.js";
import { presetFromWorkshop } from "../web/preset_pose.js";
import { loadPoseRef } from "../tools/pose_ref.mjs";

const PROBE_ID = "pose_ref_probe";
const readJson = async (p) => JSON.parse((await fs.readFile(p, "utf8")).replace(/^﻿/, ""));

async function registry(dir) {
  const poses = {};
  for (const f of (await fs.readdir(dir)).filter((f) => f.endsWith(".json")).sort()) {
    const p = await readJson(path.join(dir, f));
    poses[p.pose_id] = p;
  }
  return poses;
}

const errInfo = (e) => ({ ok: false, code: e?.code ?? null, error: String(e?.message ?? e) });

async function checkPoses(dir, files) {
  const reg = await registry(dir);
  const out = [];
  for (const file of files) {
    try {
      const bytes = await fs.readFile(file);
      const entry = JSON.parse(bytes.toString("utf8").replace(/^﻿/, ""));
      const pose = presetFromWorkshop(PROBE_ID, entry);
      out.push({
        file, ok: true, action: pose.action, anchor_type: pose.anchor_type,
        support_height_m: pose.support_height_m ?? null, base: pose.source.base,
        model_sha256: pose.source.model_sha256, sha256: createHash("sha256").update(bytes).digest("hex"),
      });
    } catch (e) {
      out.push({ file, ...errInfo(e) });
    }
  }
  return { mode: "poses", registered_pose_ids: Object.keys(reg).sort(), results: out };
}

async function checkPlacement(placementPath, dir) {
  const poses = await registry(dir);
  try {
    const raw = await readJson(placementPath);
    const ref = await loadPoseRef(raw, placementPath, poses);
    if (ref) poses[raw.pose_id] = ref.pose;
    const p = validatePlacement(raw, poses);
    return {
      mode: "placement", ok: true, validator: "tools/pose_ref.mjs loadPoseRef + web/vrm_math.js validatePlacement",
      pose_id: p.pose_id, action: p.action, anchor_type: p.anchor_type, pose_ref: p.pose_ref,
      pose_ref_sha256: ref?.sha256 ?? null, pose_kind: ref ? "pose_ref" : "registered",
      support_height_m: poses[p.pose_id].support_height_m ?? null,
    };
  } catch (e) {
    return { mode: "placement", ...errInfo(e) };
  }
}

const [mode, a, ...rest] = process.argv.slice(2);
let result;
if (mode === "poses") result = await checkPoses(a, rest);
else if (mode === "placement") result = await checkPlacement(a, rest[0]);
else {
  console.error("usage: poses <registry_dir> <file>... | placement <placement.json> <registry_dir>");
  process.exit(2);
}
process.stdout.write(JSON.stringify(result) + "\n");
