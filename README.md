# micut_inspect — 기하 산출물 분석 도구

사진 위에 물체 라벨·영역, 후보 ID·영역·중심점, 선택 픽셀의 깊이·월드 좌표를 표시해
"내가 보는 위치 == 코드가 읽는 위치"를 확인한다. 입력 폴더는 읽기 전용이다.

## 실행

```bash
# 헤드리스: 픽셀 인덱스 u(열),v(행) 질의 → 오버레이 PNG + report.json
python -m micut_inspect --input-dir data --out out/sample1 --pick 200,850 --pick 695,461

# 대화형: hover 시 상태바에 값 표시, 클릭으로 선택 (1 원본 / 2 물체 / 3 후보 / u 취소 / s 저장)
python -m micut_inspect --input-dir data --out out/sample1 --show

python -m pytest -q tests
```

출력: `overlay_objects.png`, `overlay_candidates.png` (원본과 같은 좌표, 오른쪽에 범례),
`report.json` (입력 경고, 물체·후보 통계, 선택 픽셀), `picks.json` (대화형 선택).

## 좌표 규약

- 픽셀 인덱스 `(u, v)` ↔ 배열 `[v, u]`. 픽셀 중심 이미지 좌표 = `(u + 0.5, v + 0.5)`.
- 깊이 = 카메라 z (m). `p_world = R @ p_cam + t`, 역변환 `R.T`. R 은 det≈-1 (축 반전 포함).
- 물체 ID(`masks.png`)와 후보 ID(`candidates.png`)는 별개. 물체는 JSON label 로 찾는다.

## 표시 기호 (후보 오버레이)

- `X`: JSON `center_world` 를 재투영한 위치 / `◇`: 후보 마스크의 픽셀 무게중심 (월드 중심 아님)
- 빨강 줄무늬: 바닥 후보 ∩ table, 자홍 줄무늬: 바닥 후보 ∩ 미분류

---

# micut_place — 기본 서기 배치 (수동 / 규칙 / Jev)

`micut_inspect` 로 읽은 기하 입력과 `stand_model_manifest.json` 으로 기본 서기 위치를 검사·선택하고,
IK·렌더 협의 계약의 렌더 입력을 내보낸다. 착석은 구현되어 있지 않다 ([docs/SEATING_PREP.md](docs/SEATING_PREP.md)).

```bash
# 수동: 분석 도구에서 고른 바닥 픽셀. 검사 통과 시에만 렌더 입력 출력
python -m micut_place manual --input-dir data --manifest data/stand_model_manifest.json --pick 150,900 --out out/stand_manual
#   --connection-test : 배치 검사는 실패했지만 관측 바닥점인 경우 연결 확인용으로 출력 (유효 배치 아님)

# 자동: 격자 후보 생성·검사 → 규칙 순위 → Jev Choice (TYPESAFE_API_KEY 없으면 규칙 폴백)
python -m micut_place auto --input-dir data --manifest data/stand_model_manifest.json --selector jev --out out/stand_auto
#   --selector rule / --jev-mock resp.json / --jev-min-confidence X / --render-report CAND_ID=report.json

# 렌더 (팀 VRM 렌더러, npm 의존성 필요) 후 외형 상자 근사와 비교
node tools/render_vrm.mjs --model "model/<file>.vrm" --spatial out/stand_manual/render_input/spatial_info.json \
  --placement out/stand_manual/render_input/placement.json --out out/render_manual
python -m micut_place compare-render --decision out/stand_manual/decision.json --render-report out/render_manual/vrm_render_report.json
```

출력: `render_input/placement.json`(계약 필드만), `render_input/spatial_info.json`(원본 바이트 복사),
`decision.json`(선택 출처·사유·검사·Jev 기록), `candidates.json`, `overlay_stand.png`.

## 실제 메시 검사 · Blender 렌더 · 깊이 합성

```bash
B="C:/Program Files/Blender Foundation/Blender 5.1/blender.exe"   # 계약은 5.2, 5.1.2 에서 동작 확인
# 1) 서기 메시 내보내기 (모델 1회). micut_ik.blender_adapter.prepare_model 그대로 사용 → data/stand_shape.npz 로 복사
"$B" --background model/legend_pretty_miku_look.blend --python-exit-code 1 --python tools/export_stand_shape.py -- \
  --placement out/stand_manual/render_input/placement.json --spatial data/spatial_info.json --out out/stand_shape
# 2) --shape 를 주면 상자 대신 실제 메시로 화면·충돌·발바닥·가림 검사
python -m micut_place auto --input-dir data --manifest data/stand_model_manifest.json --shape data/stand_shape.npz --out out/stand_auto_mesh
# 3) Blender 렌더 (팀 렌더러) → 사진 깊이를 반영한 합성
"$B" --background model/legend_pretty_miku_look.blend --python-exit-code 1 --python tools/render_stand.py -- \
  --placement out/stand_manual/render_input/placement.json --spatial data/spatial_info.json --out out/blender_render_manual
python -m micut_place compose --input-dir data --manifest data/stand_model_manifest.json --shape data/stand_shape.npz \
  --render-dir out/blender_render_manual --out out/compose_manual
```

메시 모드 판정: `framing_mesh`(렌더러 projection_report 와 같은 정점 bbox, in_frame/cropped), `observed_obstacles`
(높이 5cm 띠별 메시 볼록 껍질+5cm vs 관측 점), 발바닥 = 발 vertex group 정점, `visibility`(정점별 사진 깊이 비교:
free/surface/hidden/off_image), `unobserved_collision`: 관측면 뒤 정점만 있으면 `accepted_occluded`(합성에서 가려지므로
허용, 2026-11-02 결정), 화면 밖·깊이 없음 정점이 있으면 `unknown`. 관측된 물체와의 충돌(`observed_obstacles`)은 그대로 제외 사유.
화면 잘림은 상자·메시·렌더 보고서 모두 공통 정책(`micut_place/framing.py`, 아래 "화면 잘림 기준")으로 판정한다.
이전 `allow_crop`·`min_visible_vertex_fraction` 정책 키(와 `policies/stand_allow_crop.json`)는 이것으로 대체되어 거부한다.
깊이 경계 틈으로 캐릭터가 비쳐 보이는 것은 사진과 같은 동작이므로 보정하지 않는다.
합성 출력: `composite_depth.png`, `composite_flat.png`, `occlusion_mask.png`(하늘=보임, 자홍=실제 물체에 가려짐), `compose_report.json`.

## 화면 잘림 기준 (`micut_place/framing.py`, 2026-11-24)

- 필수 1: 얼굴·몸통·해당 포즈의 핵심 부위가 프레임 밖으로 잘리지 않는다. 필수 2: 캐릭터 전체의 95% 이상이 프레임 안.
  95% 는 캐릭터가 사진을 차지하는 비율이 아니다 (멀리 있어 작아도 전신이 안이면 만족). 두 조건은 별개다.
- 순위: 필수를 통과한 후보 중 전신이 프레임 안인 후보(`tier: full_body`)를 부분 잘림(`partial`)보다 앞에 둔다.
- 전체 비율 = 정점 수 비율(`visible_vertex_fraction`, 프레임 안 정점 / 전체 정점). 화면 면적 비율이 아니다.
- 부위 판정 근거: 전신(정점 또는 정점을 감싸는 상자)이 프레임 안 → 모든 부위 안 (검증) / 몸 캡슐 끝점(관절)이 프레임 밖
  → 그 부위 잘림 (검증) / 그 밖은 `unknown`. 캡슐 끝점이 모두 안이어도 통과로 확정하지 않는다(반지름 85 백분위).
  얼굴은 머리 캡슐로 본다. 핵심 부위(제안 규칙): combo arms/wrists/fingers 의 쪽 손·아래팔, coop 이면 양손.
- 결과는 `fail` / `unknown` / `pass` 와 단계(`predicted_reference_box`, `predicted_reference_mesh`, `predicted_pose_box`,
  `rendered`)로 남긴다. `unknown` 후보는 status `unknown` 으로 순위·선택에 넣지 않는다 (상자 `possibly_cropped` 도 여기).
  `--render-report CAND=report.json` 은 같은 폴더 `model_manifest.json` 캡슐로 렌더 판정을 확정해 다시 계산한다.
- 사진 물체에 의한 가림은 화면 밖 잘림과 따로 기록한다 (합성 `occluded_fraction`). 착석(`sit`)은 아직 전신 필수 정책 그대로다.

## 전체 연결 파이프라인 (`tools/run_pipeline.py`, 실험)

포즈 후보 → combo 변환 → pose_ref 부착 → 배치(`--pose-checks`, Jev/규칙) → IK 렌더 → 합성 → 렌더 후 검증.

```bash
# 변환기 준비 (한 번): presets/tools/combo-to-pose (micut-presets feat/combo-to-pose 사본, 수정하지 않음)
cd presets/tools/combo-to-pose && npm install && cd -
python tools/run_pipeline.py --input-dir data/chair2_v5 --pose-candidates data/chair2_v5_pose/pose_candidates.json   --model "model/<file>.vrm" --out out/pipeline_chair2 --selector jev
#   --probe-anchor X,Z / --positions-per-pose 3 / --max-render-attempts 3 / --preset-library <json>
```

- 변환(`micut_place/pose_convert.py`): 원본 후보 사본에 변환기를 `--all` 로 돌린다(등록 이름이 있어도 후보 combo 가 등록
  파일과 다를 수 있음). 부착은 `run/pose_candidates_with_ref.json` 에만 하고, `pose_ref = poses_runtime/<cid>.json`,
  `pose_id = gen_<cid>`(임시, 생성 책임 미합의), `ik_supported`·`conversion` 을 남긴다. 변환 파일의
  `converter.input_combo_sha256` 이 후보 combo 의 JS JSON 해시와 다르면 붙이지 않는다. 변환 실패·IK 미지원 후보는
  배치 분류에서 `CONVERSION_FAILED`·`IK_UNSUPPORTED_BY_CONVERTER` 로 빠진다.
- 탐색 위치는 기준 포즈 규칙 1순위 위치(없으면 `--probe-anchor` 필요). 렌더는 `render_input/` 의 spatial_info 옆에 복사된
  depth·mask·validity 로 사진 물체 관통 검사까지 한다.
- 선택 결과가 렌더 후 검증(`pass_checked`)을 통과하지 못하면 다음 선택지(규칙 순위)를 `--max-render-attempts` 까지
  렌더한다. 끝까지 없으면 `status: no_verified_render` 로 끝내고 억지로 고르지 않는다.
- 출력: `pipeline_summary.json`(단계별 기록), `final.jpg`·`result.json`(통과 시), `sheet.png`, `attempts/<n>/`.
- 변환기 presets 데이터(0.6.5)와 후보 `preset_library_version` 이 다르면 `preset_version_differs: true` 로 기록한다.

## Jev API 키

키는 코드에 넣지 않는다. 우선순위: 환경 변수 `TYPESAFE_API_KEY` > `--jev-key-file` > 저장소 루트 `.env`
(`TYPESAFE_API_KEY=...` 한 줄, 커밋 금지) > `%USERPROFILE%\.typesafe\api_key`.

```powershell
[Environment]::SetEnvironmentVariable('TYPESAFE_API_KEY', '<키>', 'User')   # 영구 (VS Code 재시작 후 적용)
# 또는 재시작 없이: 키 한 줄을 파일로
New-Item -ItemType Directory -Force "$HOME\.typesafe" | Out-Null; Set-Content -NoNewline -Encoding ascii "$HOME\.typesafe\api_key" '<키>'
python -m micut_place jev-ping --out out/jev_ping   # 실제 API 연결 확인 (장면 데이터 없음, 배치 결정 아님)
```

## 판정 기준 요약

- 필수(실패 시 제외): 바닥 후보 ∩ floor 라벨, 바닥 높이 ±5cm, 가정 발바닥(0.24×0.09m) 표본이 관측 바닥 위,
  발 영역 10cm 안에 받침·미분류 점 없음, 외형 상자 범위(+5cm) 안에 관측된 높은 장애물 없음, 확정 잘림 아님.
- 화면 판정은 manifest 외형 상자 투영: `guaranteed_in_frame` / `possibly_cropped`(불확실, 렌더로 확인) /
  `certainly_cropped`(상자의 한 면이 통째로 화면 밖 → 메시가 그 면에 닿으므로 잘림 확정).
- 상자 모드(`--shape` 없음): `unobserved_collision=unknown`, `body_collision`·`foot_contact_ik`·`render_framing`=`not_checked`.
  메시 모드는 아래 "실제 메시 검사" 참고.
- Jev 에는 불투명 키(A, B…)와 좌표 없는 요약만 보낸다. 확률은 구도 선호 신호일 뿐 안전성 근거가 아니다.
- `decision.json` 스키마(`micut.stand_decision/0.1`)와 정책 수치는 **제안이며 미합의**다.

## 착석 (sit_default, v0.1)

```bash
# 1) 깊이 파이프라인 (기하 담당 depth/). 실측값이 없으면 --ref 는 가정이므로 기록해 둘 것
uv run --no-project --python 3.12 --with-requirements depth/requirements.txt python depth/pipeline.py data/chair2.jpg \
  --labels "floor,bench,mirror,window,wall,rack" --ref "bench=0.47"
# 2) 기하만으로 후보 생성 → 1순위 후보의 render_input 출력
python -m micut_place sit --input-dir out/chair2 --manifest data/stand_model_manifest.json --out out/sit_geo
# 3) 그 배치로 포즈 메시 내보내기 (렌더 없이)
"$B" --background model/legend_pretty_miku_look.blend --python-exit-code 1 --python tools/render_stand.py -- \
  --placement out/sit_geo/render_input/placement.json --spatial out/sit_geo/render_input/spatial_info.json \
  --out out/sit_shape --inspect-only --export-shape
# 4) 메시 검사 + Jev 선택 → 렌더 → 깊이 합성
python -m micut_place sit --input-dir out/chair2 --manifest data/stand_model_manifest.json \
  --shape out/sit_shape/shape.npz --shape-manifest out/sit_shape/model_manifest.json --out out/sit
"$B" --background model/legend_pretty_miku_look.blend --python-exit-code 1 --python tools/render_stand.py -- \
  --placement out/sit/render_input/placement.json --spatial out/sit/render_input/spatial_info.json --out out/sit_render --export-shape
python tools/compose_depth.py --placement-repo . --input-dir out/chair2 --render-dir out/sit_render --out out/sit_compose
```

- 후보: 좌석 후보(`seats[]`) 좌판의 수평 긴 축에 수직인 두 방향, 긴 축을 따라 10cm 간격. 기준점은 앞 가장자리 15cm 안쪽,
  Y = 관측 좌판 높이. 좌판 높이는 포즈 허용 범위(`poses/sit_default.json`, 0.30~0.60m) 안이어야 한다.
- 필수: 골반 지지 영역(좌우 ±15cm, 뒤 12cm·앞 5cm) 표본 90% 이상이 같은 물체의 좌판 높이 관측 점,
  발 접촉점(렌더 manifest IK 결과) 주변이 관측 바닥, 몸 캡슐(머리카락·치마 제외) 충돌 없음, 전신 화면 안.
- 지지 영역: 좌판 범위 +10cm, 높이 [좌판−10cm, 좌판 p98+4cm] 관측 점은 라벨과 무관하게 좌판으로 보고 충돌에서 뺀다.
- 외형(머리카락·치마) 접촉은 메시 표면 거리 3cm 로 계산해 `APPEARANCE_CONTACT` 경고로 남긴다 (물리 없음, 합성으로 확인).
- 좌판 높이가 같으면 다리 IK 가 같으므로 한 좌석의 후보는 같은 shape 를 회전·이동해 검사한다 (높이 차 2cm 초과 시 경고).
- 등받이 방향 판단·의자 여러 개·팔걸이는 아직 없다 (v0.1 은 등받이 없는 벤치 기준).

## 포즈 후보 × geometry.v5 조합 선택 (`combo`, 제안 v0.2)

포즈 담당의 `micut.pose_candidates/0.2`(조합 `micut-pose-combo/0.6`)와 같은 사진의 `geometry.v5` 결과를 받아,
지원되는 포즈 후보마다 기존 서기·착석 후보 생성·검사로 위치·방향을 정하고 조합 하나를 고른다 (규칙 / Jev, 실패 시 규칙 폴백).

```bash
python -m micut_place combo --input-dir data/chair2_v5 --pose-candidates data/chair2_v5_pose/pose_candidates.json \
  --manifest data/stand_model_manifest.json --selector rule --out out/combo_chair2_v5
#   착석 메시 검사: --sit-shape data/chair2/sit_shape.npz --sit-shape-manifest data/chair2/sit_shape_manifest.json
#   --preset-library (기본 human/data/presets_v060.json) / --job-id J (포즈 후보 job_id 대조) / --jev-mock resp.json
```

- 지원 판단은 프리셋 라이브러리의 base 정의로 한다: 서기 = family stand·support [feet] (B01~B03),
  착석 = family chair·support [seat, feet]·seatHeight 조절 (B05). 그 밖(한 발, 쪼그리기, 바닥 앉기, B06 걸터앉기,
  B07 높은 좌석, 공중, 벽 기대기)은 `UNSUPPORTED_*` 로 제외한다.
- 기본 검사는 기준 포즈(`stand_default` 외형 상자/메시, `sit_default` 메시) 기준이다. 조합 포즈 자체 형상은 `not_checked`.
  서기 포즈별 검사는 `--pose-checks` (아래).
- v5 `depth_validity.png` 를 깊이 유효 마스크에 더한다. `inferred_surfaces` 는 지지면으로 쓰지 않는다. 테이블 위 좌석 제외.
- 포즈 출처 (합의: IK 는 combo 를 받지 않고 배치도 combo 를 변환하지 않음, `micut_place/pose_source.py`):
  1. 후보에 `pose_ref`(작업창 export 항목 파일)와 `pose_id`가 있으면 그 파일. **필드 이름·위치는 제안**이다
     (포즈 쪽 people.json 의 `pose_ref` 는 인물 관측 파일이라 의미가 다름). 기준 폴더는 pose_candidates.json 폴더로 가정.
     경로·크기·pose_id 규칙은 IK(`tools/pose_ref.mjs`)와 같게 검사하고, IK 변환기(`web/preset_pose.js`)로 읽히는지 확인.
  2. 없으면 `combo_ref` 와 같은 등록 포즈 중 **등록 파일의 combo 해시가 후보 combo 해시와 같은 것**만
     (`source.combo_sha256` + `combo_hash_rule`, 제안 필드. 규칙은 `micut_place/combo_hash.py`, 벡터는
     `tests/fixtures/combo_hash_vectors.json`). 지금 `poses/` 에는 해시가 없어 `REGISTRY_COMBO_HASH_MISSING`.
  3. 둘 다 아니면 미지원(`NO_POSE_SOURCE` 등). 다른 포즈로 대체하지 않는다. 남는 후보가 없으면 `NO_VERIFIED_POSE_SOURCE`.
- 착석은 후보 `requires.seat_height_m` 과 IK 범위(`pose_ref` 는 IK 변환 결과, 등록 포즈는 `support_height_m`)의
  교집합만 쓰고 `pose_source.seat_height_ranges` 에 둘 다 기록한다. 어느 쪽을 계약값으로 정하지 않는다.
- 출력 `placement_selection.json`(`micut.placement_selection/0.2`, **제안·미합의**): `placement` 는 `micut.result/0.1` 의
  placement 와 같은 7개 필드. 선택된 후보는 `pose_candidate` 에 원본 그대로 담고, `pose_source`·`preserve`·`render_request`
  를 함께 기록한다. 실패 시 `status: failed` + `error.kind`
  (`insufficient_info` / `unsupported` / `requirement_unmet` / `check_failed` / `input_mismatch`).
- 렌더 입력: 포즈 출처가 확인된 후보를 고르면 `render_input/placement.json`(IK 계약 필드 + `pose_ref` + 원본 `preserve`),
  `render_input/spatial_info.json`, `render_input/poses_runtime/<파일>`(pose_ref 원본 바이트 복사)을 쓴 뒤, 그 위치에서
  IK 의 렌더 전 검사(`micut_place/check_render_input.mjs` = `loadPoseRef` + `validatePlacement`)를 실행한다.
  통과해야 `render_request.allowed: true` 와 `placement.pose_id` 가 채워진다. 실패·node 없음이면 렌더 입력을 지우고
  `RENDER_INPUT_CHECK_FAILED`. 렌더는 실행하지 않는다(`render_status: not_run_by_placement`).
- `preserve` 는 원본 후보 값을 그대로 넣는다(없으면 넣지 않음). IK 가 적용·보고하는 코드는 아직 없어
  `preserve.ik_applied` 는 `unknown`.
- 렌더 입력에는 렌더러의 사진 물체 관통 검사용 `depth.npy`·`masks.png`·깊이 유효 마스크도 원본 바이트 그대로
  복사한다(`render_request.check.scene_files`). 빠지면 그 검사는 렌더러에서 계산되지 않는다.
- 선택 결과의 `checks.reference_shape_checks` 는 기준 포즈(`stand_default`/`sit_default`) 외형 검사다. 선택 포즈의
  화면 판정은 `checks.pose_specific_framing` 이고, 포즈별 외형이 없으면 `unknown` 이다.
- **포즈 × 위치 (실험, `micut_place/pose_view.py`)**: `--positions-per-pose 3 --pose-bounds pose_bounds.json`.
  - 포즈별 외형: `tools/probe_pose_bounds.py` 가 pose_ref 마다 IK 렌더를 한 번 돌려 매니페스트
    `normalized_local_bounds_m`(포즈·IK 후 전체 메시를 감싸는 캐릭터 기준 상자)를 모은다. 그 상자를 위치마다 투영해
    잘림(`guaranteed_in_frame`/`possibly_cropped`/`certainly_cropped`)과 화면 속 크기(상자 투영 높이 / 이미지 높이,
    실제 높이의 상한)를 렌더 전에 예측한다. 없으면 `unknown`. 부위별 가시성은 렌더 전 `unknown`.
  - 위치 다양화: 거리 구간(카메라~기준점 수평 거리 1.5·3.0 m 경계) × 좌/중/우(기준점 u / 폭 1/3·2/3 경계) 칸마다
    점수가 좋은 위치를 고르고, 같은 포즈 안에서 0.5 m 이상 떨어뜨린다. 포즈당 최대 3곳, 선택지 최대 12개.
    탈락 위치를 되살리지 않는다. 점수(부분 잘림·선호 키 40–65%·발밑 5%·bbox 물체 겹침·장애물 여유 가중합)는
    탈락 기준이 아니며 값은 모두 실험 초기값이다(`--view-policy` 로 덮어쓰기).
  - `--export-options`: 선택지마다 `options/<순번>_<포즈>_<위치>/render_input` 을 쓰고 IK 렌더 전 검사(비교용).
  - Jev 요청은 포즈와 위치를 함께 고르고 위 화면 잘림 기준을 전달하며, 이미지가 아닌 글 요약임을 밝힌다.
- **포즈별 지지·장애물·화면 검사 (실험, `--pose-checks`, `micut_place/pose_checks.py`)**: `--pose-bounds` 가
  `micut.pose_bounds/0.2`(탐색 렌더 manifest 의 몸 캡슐 14개·IK 발 접촉점·다리 IK 보고 포함)여야 한다.
  - 기준 포즈 공간 후보 전부(탈락 포함)에서 위치 사유(바닥 영역·높이·화면 안 픽셀)만 기준 결과를 쓰고, 그 포즈로 다시 검사한다:
    `observed_obstacles` = 몸 캡슐+5 cm vs 관측된 높은 점 (필수, 머리카락·치마 제외) / `appearance_box` = 포즈 외형 상자
    (경고 `APPEARANCE_BOX_CONTACT`, 렌더 `penetration_scene` 로 확인) / `support` = IK 발 접촉점 중심 가정 발바닥
    표본 (필수, 발 접촉점 없으면 `unknown`) / `framing_policy` = 포즈 상자 + 캡슐 끝점 (렌더 전 예측).
  - 포즈별 데이터가 없으면 그 포즈는 `pose_checks_unknown` (기준 포즈 결과로 대신하지 않음). 모두 그러면 `POSE_CHECKS_UNKNOWN`
    (`insufficient_info`). 기준 결과는 각 후보 `reference` 에 남는다. 평가 기록: `pose_checks.json`.
  - 탐색 위치 한 곳의 값을 다른 위치에 쓰는 근사다(`PROBE_POSITION_REUSE`). 렌더 후 확인: `micut_place/render_verify.py`,
    실험 실행기 `tools/verify_pose_positions.py` (렌더·합성·검증·비교 시트). chair2 결과: `docs/MID_DISTANCE_CHAIR2.md`.
  - 변환기 표시(가정 필드): `ik_supported: false` → `IK_UNSUPPORTED_BY_CONVERTER`, `conversion.ok: false`/`status: failed`
    → `CONVERSION_FAILED` 로 건너뛴다. 표시가 없으면 추측하지 않는다.
- 이전 실행이 남긴 `render_input/`·`options/` 은 시작할 때 지우고 `decision.json` 에 기록한다. 쓰기 직전 검사(`render_guard_violations`)에
  걸리면 결과를 쓰지 않고 종료 코드 3. 형식 예시: `examples/combo_synthetic/` (합성 입력).
- 기하 v5 에 job_id·사진 해시가 없어 두 입력이 같은 사진인지 증명할 수 없다 → `pairing.status` 는 최대 `unverified`.
  모순(좌석·면 ID 없음, scene.source 불일치, job_id 불일치)이 있으면 `INPUT_MISMATCH` 로 실패.
