// combo -> pose_ref converter (micut-presets, same engine that produced baked/poses.json).
//
// A combo (micut-pose-combo/0.6, e.g. a Pose-stage candidate) is a list of part IDs. IK/render needs the
// final bone transforms, which only the preset workshop engine computes (arm IK, two-hand sets, fingers,
// arm-warmer correction, face contacts). This tool runs that engine headless (engine/ = copy of the PM
// workshop v0.6.0 runtime, see engine/SOURCES.json) and writes one workshop export entry per combo: the
// exact format of one item of baked/poses.json, which the IK repo reads as `pose_ref`
// (MICUT-ik feat/vrm-render, web/preset_pose.js). The engine page reads library/library.json and
// combos/ of this repo, so converted combos and the published baked poses come from the same data.
//
// Setup once:  cd tools/combo-to-pose && npm install         (three 0.186.1, @pixiv/three-vrm 3.5.5, playwright)
// Usage:
//   node tools/combo-to-pose/combo_to_pose.mjs --combo in.json --out out.json --model <miku.vrm>
//   node tools/combo-to-pose/combo_to_pose.mjs --candidates <run>/pose_candidates.json --model <miku.vrm>
//     -> <run>/poses_runtime/<candidate_id>.json for every candidate without combo_ref, + index.json
//   options: --out-dir <dir>   (with --candidates; default: poses_runtime next to pose_candidates.json)
//            --all             (with --candidates: also convert candidates that have combo_ref)
//            --preview 1       (also write <out>.png, front view, same camera as previews/)
//            --chrome <exe>    (default $CHROME_PATH, else local Chrome if found, else Playwright's Chromium)
//   --model defaults to $MICUT_VRM. The model must be the one in manifest.json (modelSha256).
// Exit codes: 0 = every requested combo converted, 1 = bad input / setup error, 2 = some combos failed.
import {chromium} from 'playwright';
import http from 'node:http';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, '../..');
const engineDir = path.join(here, 'engine');
const nodeModules = path.join(here, 'node_modules');
const TOOL = 'micut-presets/tools/combo-to-pose 1.0';
// IK accepts these bases (MICUT-ik web/preset_pose.js BASES). Others convert fine but IK rejects them.
const IK_BASES = new Set(['B01', 'B02', 'B03', 'B04', 'B05', 'B06', 'B07', 'B13']);
const SAFE_ID = /^[A-Za-z0-9_.-]{1,64}$/;
const sha = (b) => crypto.createHash('sha256').update(b).digest('hex');
const readJson = async (f) => JSON.parse((await fsp.readFile(f, 'utf8')).replace(/^\uFEFF/, ''));

function args(argv) {
  const a = {};
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (!k.startsWith('--')) throw Error(`unexpected argument ${k}`);
    const name = k.slice(2);
    if (name === 'all') { a.all = true; continue; }
    if (i + 1 >= argv.length) throw Error(`${k} needs a value`);
    a[name] = argv[++i];
  }
  return a;
}

// Static server: /w/* = engine page, with library.json and mv/ (combo list) taken from this repo.
function serve(modelPath) {
  const types = {'.js': 'text/javascript', '.mjs': 'text/javascript', '.html': 'text/html; charset=utf-8', '.json': 'application/json', '.css': 'text/css', '.png': 'image/png'};
  const inside = (dir, f) => f === dir || f.startsWith(dir + path.sep);
  const resolve = (url) => {
    if (url === '/model.vrm') return modelPath;
    if (url.startsWith('/node_modules/')) { const f = path.resolve(nodeModules, '.' + url.slice('/node_modules'.length)); return inside(nodeModules, f) ? f : null; }
    if (url === '/w/library.json') return path.join(repo, 'library', 'library.json');
    if (url.startsWith('/w/mv/')) { const dir = path.join(repo, 'combos'), f = path.resolve(dir, '.' + url.slice('/w/mv'.length)); return inside(dir, f) ? f : null; }
    if (url.startsWith('/w/')) { const f = path.resolve(engineDir, '.' + url.slice('/w'.length)); return inside(engineDir, f) ? f : null; }
    return null;
  };
  const server = http.createServer((req, res) => {
    try {
      const file = resolve(decodeURIComponent(new URL(req.url, 'http://localhost').pathname));
      if (!file || !fs.existsSync(file) || !fs.statSync(file).isFile()) { res.writeHead(404); res.end(); return; }
      res.setHeader('Content-Type', types[path.extname(file)] || 'application/octet-stream');
      res.setHeader('Cache-Control', 'no-store');
      fs.createReadStream(file).on('error', () => res.destroy()).pipe(res);
    } catch { res.writeHead(400); res.end(); }
  });
  return new Promise((ok) => server.listen(0, '127.0.0.1', () => ok(server)));
}

// Same capture as the baked/poses.json export, for one combo.
async function convert(page, combo, name) {
  return page.evaluate(async ({combo, name}) => {
    const w = window.workshop, s = await import('./scene.js');
    const a = w.apply(combo, {replace: true});
    if (!a.ok) return {error: String(a.error || 'apply failed')};
    const snap = w.snapshot();
    const nodes = [];
    s.vrm.scene.traverse((n) => { if (n.isBone) nodes.push({name: n.name, position: n.position.toArray(), rotation: n.quaternion.toArray(), scale: n.scale.toArray()}); });
    const morphs = s.meshes.map((m, index) => ({index, name: m.name, weights: Object.fromEntries(Object.entries(m.morphTargetDictionary || {}).map(([k, i]) => [k, m.morphTargetInfluences[i]]))}));
    const hips = s.bone('hips');
    return {entry: {
      name, hips_position: snap.pose.hips.position,
      bones: Object.fromEntries(Object.entries(snap.pose).map(([k, v]) => [k, v.rotation])),
      expression: snap.expressions,
      bone_positions: Object.fromEntries(Object.entries(snap.pose).map(([k, v]) => [k, v.position])),
      hips_local_position_absolute: hips.position.toArray(),
      root_transform: {position: snap.rootPosition, rotation: s.vrm.scene.quaternion.toArray(), scale: s.vrm.scene.scale.toArray()},
      raw_morphs: snap.rawMorphs, mesh_morphs: morphs, raw_bone_transforms: nodes,
      combo: snap.combo, status: a.status, notices: a.notices,
    }};
  }, {combo, name});
}

async function main() {
  const a = args(process.argv.slice(2));
  if (!!a.combo === !!a.candidates) throw Error('give exactly one of --combo <file> or --candidates <pose_candidates.json>');
  if (a.combo && !a.out) throw Error('--combo needs --out <file>');
  if (!fs.existsSync(path.join(nodeModules, 'three'))) throw Error(`run "npm install" in ${here} first`);
  const modelArg = a.model || process.env.MICUT_VRM;
  if (!modelArg) throw Error('give --model <miku.vrm> (or set MICUT_VRM)');
  const modelPath = path.resolve(modelArg);
  if (!fs.existsSync(modelPath)) throw Error(`model not found: ${modelPath}`);
  const modelSha = sha(await fsp.readFile(modelPath));
  const manifest = await readJson(path.join(repo, 'manifest.json'));
  if (manifest.modelSha256 && manifest.modelSha256 !== modelSha) throw Error(`model ${modelSha} is not the preset model ${manifest.modelSha256}`);
  const version = manifest.version || null;

  const jobs = [], skipped = [];
  let outDir = null;
  if (a.combo) {
    const combo = await readJson(a.combo);
    jobs.push({id: combo?.meta?.id || path.basename(a.combo, '.json'), combo, out: path.resolve(a.out)});
  } else {
    const cand = await readJson(a.candidates);
    outDir = path.resolve(a['out-dir'] || path.join(path.dirname(path.resolve(a.candidates)), 'poses_runtime'));
    for (const c of cand.candidates || []) {
      const id = c.candidate_id;
      if (!SAFE_ID.test(String(id))) throw Error(`candidate_id ${JSON.stringify(id)} is not a safe file name`);
      if (c.combo_ref && !a.all) { skipped.push({candidate_id: id, reason: `registered pose ${c.combo_ref} (use pose_id)`}); continue; }
      if (!c.combo) { skipped.push({candidate_id: id, reason: 'no combo'}); continue; }
      jobs.push({id, combo: c.combo, out: path.join(outDir, `${id}.json`)});
    }
  }

  const results = [];
  if (jobs.length) {
    const server = await serve(modelPath);
    const chrome = a.chrome || process.env.CHROME_PATH || ['C:/Program Files/Google/Chrome/Application/chrome.exe', '/usr/bin/google-chrome'].find((p) => fs.existsSync(p));
    const browser = await chromium.launch({headless: true, ...(chrome && fs.existsSync(chrome) ? {executablePath: chrome} : {}), args: ['--enable-unsafe-swiftshader']});
    const pageErrors = [];
    try {
      const page = await browser.newPage({viewport: {width: 1500, height: 1000}});  // same layout as the previews/ export
      page.on('pageerror', (e) => pageErrors.push(String(e)));
      await page.goto(`http://127.0.0.1:${server.address().port}/w/index.html`);
      await page.waitForFunction(() => window.ready, {}, {timeout: 180000});
      if (a.preview) await page.addStyleTag({content: '#viewport{width:650px!important;height:650px!important;flex:none!important} #viewport canvas{width:650px!important;height:650px!important}'});
      for (const job of jobs) {
        const r = await convert(page, job.combo, job.combo?.meta?.name || job.id);
        if (r.error) { results.push({candidate_id: job.id, ok: false, error: r.error}); continue; }
        const e = r.entry;
        if (e.combo.modelSha256 !== modelSha) { results.push({candidate_id: job.id, ok: false, error: `engine model ${e.combo.modelSha256} != loaded file ${modelSha}`}); continue; }
        e.converter = {tool: TOOL, presets_version: version, input_combo_sha256: sha(JSON.stringify(job.combo))};
        await fsp.mkdir(path.dirname(job.out), {recursive: true});
        await fsp.writeFile(job.out, JSON.stringify(e));
        if (a.preview) {
          await page.evaluate(async () => { const s = await import('./scene.js'); for (const n of s.scene.children) if (n !== s.vrm.scene && !n.isLight) n.visible = false; window.workshop.view('front'); });
          await page.locator('#viewport canvas').screenshot({path: job.out.replace(/\.json$/, '.png')});
        }
        const base = e.combo.base?.id;
        results.push({candidate_id: job.id, ok: true, file: outDir ? path.basename(job.out) : job.out, base,
          ik_supported: IK_BASES.has(base), status: e.status, notices: (e.notices || []).map((n) => (typeof n === 'string' ? n : n.text))});
      }
    } finally {
      await browser.close();
      server.close();
    }
    if (pageErrors.length) for (const r of results) r.page_errors = pageErrors;
  }

  const summary = {tool: TOOL, presets_version: version, model_sha256: modelSha, converted: results, skipped};
  if (outDir) {
    await fsp.mkdir(outDir, {recursive: true});
    await fsp.writeFile(path.join(outDir, 'index.json'), JSON.stringify(summary, null, 2));
  }
  console.log(JSON.stringify(summary, null, 2));
  return results.every((r) => r.ok) ? 0 : 2;
}

main().then((code) => process.exit(code), (e) => { console.error(`combo_to_pose: ${e.message}`); process.exit(1); });
